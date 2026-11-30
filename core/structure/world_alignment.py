"""Evidence-based structural alignment. Never complete a room from missing planes."""
from dataclasses import dataclass, asdict
from itertools import combinations
from pathlib import Path
import json
import numpy as np
from scipy.spatial import cKDTree, Delaunay
from scipy.sparse.csgraph import connected_components


def unit(v):
    v = np.asarray(v, dtype=float)
    if v.shape != (3,) or not np.isfinite(v).all() or np.linalg.norm(v) < 1e-12:
        raise ValueError('Expected finite nonzero 3-vector')
    return v / np.linalg.norm(v)


def vector_rotation(source, target):
    """Stable proper rotation, including parallel and antiparallel vectors."""
    a, b = unit(source), unit(target)
    c = float(np.clip(a @ b, -1, 1))
    cross = np.cross(a, b)
    s = np.linalg.norm(cross)
    if s < 1e-10:
        if c > 0:
            return np.eye(3), np.array([1., 0, 0]), 0.
        basis = np.eye(3)[np.argmin(np.abs(a))]
        axis = unit(np.cross(a, basis))
        return 2*np.outer(axis, axis)-np.eye(3), axis, 180.
    axis = cross/s
    K = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    R = np.eye(3) + s*K + (1-c)*(K @ K)
    return R, axis, float(np.degrees(np.arctan2(s, c)))


def transform_plane(plane, rotation, translation):
    p = np.asarray(plane, dtype=float)
    p = p/np.linalg.norm(p[:3])
    n = np.asarray(rotation) @ p[:3]
    return np.r_[n, p[3]-n @ np.asarray(translation)]


def transform_pose(pose, rotation, translation):
    """World-to-camera extrinsic under q = A*x + b."""
    R = np.asarray(pose['R'], dtype=float) @ rotation.T
    t = np.asarray(pose['t'], dtype=float).reshape(3) - R @ translation
    return {**pose, 'R': R.tolist(), 't': t.tolist(), 'C': (-R.T @ t).tolist()}


def dimension_record(points, stage, subset='same_observed_points', frame='input_world'):
    p = np.asarray(points).reshape(-1, 3)
    return {'stage': stage, 'point_subset': subset, 'coordinate_frame': frame,
            'point_count': len(p), 'bounding_box_definition': 'axis_aligned_min_max',
            'bounds_min': p.min(axis=0).tolist() if len(p) else None,
            'bounds_max': p.max(axis=0).tolist() if len(p) else None,
            'extent_input_units': np.ptp(p, axis=0).tolist() if len(p) else None,
            'height_axis': '+Y', 'ceiling_height_m': None}


def dimension_change(before, after, rigid_rotation=False, tolerance=.02):
    """An AABB may change under rotation. Translation alone cannot change its extent."""
    a, b = before['extent_input_units'], after['extent_input_units']
    same = before['point_subset'] == after['point_subset'] and before['point_count'] == after['point_count']
    delta = float(b[1]-a[1]) if a is not None and b is not None else None
    explained = bool(rigid_rotation or not same or delta is None or abs(delta) <= tolerance)
    return {'before': before['stage'], 'after': after['stage'], 'height_change_input_units': delta,
            'explanation': 'AABB orientation changed' if rigid_rotation else ('Different point subset; not directly comparable' if not same else 'Translation must preserve extent'),
            'unexplained_change': not explained}


@dataclass
class StructureConfig:
    plane_distance: float = .025
    min_inliers: int = 80
    min_area: float = .20
    max_planes: int = 10
    ransac_iterations: int = 250
    fit_sample_limit: int = 20000
    horizontal_tolerance_deg: float = 12.
    vertical_tolerance_deg: float = 15.
    max_leveling_review_deg: float = 30.
    min_connected_fraction: float = .65
    coherence_cell_size: float = .15


def fit_planes(points, config=None):
    """Seeded RANSAC followed by SVD, retaining source point indices."""
    cfg = config or StructureConfig()
    points = np.asarray(points, dtype=float).reshape(-1, 3)
    if not np.isfinite(points).all():
        raise ValueError('Nonfinite structural points must be masked before fitting')
    rng = np.random.default_rng(42)
    remaining = np.arange(len(points))
    planes = []
    for _ in range(cfg.max_planes):
        if len(remaining) < cfg.min_inliers: break
        sample_ids = rng.choice(remaining, min(len(remaining), cfg.fit_sample_limit), replace=False)
        sample = points[sample_ids]
        best = np.zeros(len(sample), dtype=bool)
        for _ in range(cfg.ransac_iterations):
            triple = sample[rng.choice(len(sample), 3, replace=False)]
            n = np.cross(triple[1]-triple[0], triple[2]-triple[0])
            if np.linalg.norm(n) < 1e-8: continue
            n /= np.linalg.norm(n)
            mask = np.abs((sample-triple[0]) @ n) < cfg.plane_distance
            if mask.sum() > best.sum(): best = mask
        if best.sum() < max(3, cfg.min_inliers*len(sample)/len(remaining)): break
        centroid = sample[best].mean(axis=0)
        _, _, V = np.linalg.svd(sample[best]-centroid, full_matrices=False)
        n = V[-1]
        indices = remaining[np.abs((points[remaining]-centroid) @ n) < cfg.plane_distance]
        if len(indices) < cfg.min_inliers: break
        centroid = points[indices].mean(axis=0)
        _, _, V = np.linalg.svd(points[indices]-centroid, full_matrices=False)
        n = V[-1]
        eq = np.r_[n, -n @ centroid]
        planes.append({'equation': eq, 'indices': indices})
        remaining = np.setdiff1d(remaining, indices, assume_unique=True)
    return planes


def plane_evidence(points, candidate, up, config, point_view_ids=None):
    indices = np.asarray(candidate['indices'], dtype=int)
    p = points[indices]
    eq = np.asarray(candidate['equation'], dtype=float)
    eq = eq/np.linalg.norm(eq[:3])
    if eq[:3] @ up < 0: eq = -eq
    center = p.mean(axis=0)
    _, _, V = np.linalg.svd(p-center, full_matrices=False)
    uv = (p-center) @ V[:2].T
    extent = np.ptp(uv, axis=0)
    residual = np.abs(p @ eq[:3]+eq[3])
    cells, cell_counts = np.unique(np.floor(uv/config.coherence_cell_size).astype(int), axis=0, return_counts=True)
    tree = cKDTree(cells)
    graph = tree.sparse_distance_matrix(tree, 1.5, output_type='coo_matrix')
    _, labels = connected_components(graph, directed=False)
    masses = np.bincount(labels, weights=cell_counts)
    connected = float(masses.max()/len(p))
    alignment = float(np.degrees(np.arccos(np.clip(abs(eq[:3] @ up), 0, 1))))
    views = sorted({int(v) for index in indices for v in point_view_ids[index] if int(v) >= 0}) if point_view_ids is not None else []
    reasons = []
    area = float(np.prod(extent))
    if len(indices) < config.min_inliers: reasons.append('LOW_SUPPORT')
    if area < config.min_area or min(extent) < .15: reasons.append('SMALL_EXTENT')
    if connected < config.min_connected_fraction: reasons.append('DISCONNECTED_SUPPORT')
    if float(np.percentile(residual, 95)) > config.plane_distance*1.5: reasons.append('HIGH_PLANE_RESIDUAL')
    return {'plane_equation': eq.tolist(), 'normalized_normal': eq[:3].tolist(),
            'centroid': center.tolist(), 'inlier_count': len(indices), 'inlier_ratio': len(p)/max(len(points), 1),
            'spatial_extent_input_units': extent.tolist(), 'area_input_units_squared': area,
            'connected_support_fraction': connected,
            'normal_uncertainty_deg_approx': float(np.degrees(np.arctan2(np.sqrt(np.mean(residual**2)),max(min(extent)*np.sqrt(len(p)),1e-12)))),
            'height_distribution': dict(zip(['p05','p50','p95'], np.percentile(p @ up, [5,50,95]).tolist())),
            'residual_distribution': {'median': float(np.median(residual)), 'p95': float(np.percentile(residual,95)), 'rmse': float(np.sqrt(np.mean(residual**2)))},
            'gravity_or_prior_alignment_deg': alignment, 'support_view_ids': views,
            'multi_view_support_established': len(views) >= 2,
            'rejection_reasons': reasons, 'confidence': 'LOW' if reasons else 'GEOMETRIC_CANDIDATE',
            'classification': 'OTHER'}


def analyze_structure(points, poses=None, gravity_up=None, prior_up=None, config=None,
                      point_view_ids=None, upstream_verified=False, metric_established=False,
                      already_aligned=False, candidates=None):
    cfg = config or StructureConfig()
    points = np.asarray(points, dtype=float).reshape(-1, 3)
    if len(points) < 3 or not np.isfinite(points).all(): raise ValueError('At least three finite observed points required')
    if point_view_ids is not None and len(point_view_ids) != len(points): raise ValueError('View provenance count mismatch')
    up = unit(gravity_up if gravity_up is not None else (prior_up if prior_up is not None else [0,1,0]))
    trusted_gravity = gravity_up is not None
    poses = poses or []
    centers = np.array([(-np.asarray(p['R']).T @ np.asarray(p['t']).reshape(3)) for p in poses]).reshape(-1,3)
    raw = fit_planes(points, cfg) if candidates is None else candidates
    evidence = [plane_evidence(points, p, up, cfg, point_view_ids) for p in raw]
    q05, q95 = np.percentile(points @ up, [5,95])
    for e in evidence:
        angle = e['gravity_or_prior_alignment_deg']
        height = float(np.asarray(e['centroid']) @ up)
        if not e['rejection_reasons']:
            if angle <= cfg.horizontal_tolerance_deg:
                if height <= q05+.15:
                    e['classification'] = 'FLOOR_CANDIDATE'
                elif height >= q95-.15:
                    e['classification'] = 'CEILING_CANDIDATE'
            elif abs(90-angle) <= cfg.vertical_tolerance_deg:
                e['classification'] = 'WALL'
        if angle > cfg.horizontal_tolerance_deg:
            e['floor_rejection_reason'] = 'NORMAL_NOT_PARALLEL_TO_GRAVITY_OR_PRIOR'
        if e['classification'] == 'FLOOR_CANDIDATE':
            eq = np.asarray(e['plane_equation'])
            above = float(np.mean(centers @ eq[:3]+eq[3] > .15)) if len(centers) else None
            e['camera_above_fraction'] = above
            if above is not None and above < .8:
                e['rejection_reasons'].append('CAMERAS_NOT_ABOVE_FLOOR')
    floors = [(i,e) for i,e in enumerate(evidence) if e['classification']=='FLOOR_CANDIDATE' and not e['rejection_reasons']]
    floor_id = max(floors, key=lambda pair: pair[1]['area_input_units_squared'])[0] if floors else None
    floor = evidence[floor_id] if floor_id is not None else None
    wall_ids = [i for i,e in enumerate(evidence) if e['classification']=='WALL']
    relations = []
    for i,j in combinations(range(len(evidence)),2):
        p1, p2 = np.asarray(evidence[i]['plane_equation']), np.asarray(evidence[j]['plane_equation'])
        angle = float(np.degrees(np.arccos(np.clip(abs(p1[:3] @ p2[:3]),0,1))))
        direction = np.cross(p1[:3],p2[:3])
        origin = np.linalg.lstsq(np.vstack([p1[:3],p2[:3]]), -np.array([p1[3],p2[3]]), rcond=None)[0] if np.linalg.norm(direction)>1e-8 else None
        support = None
        if origin is not None:
            line = unit(direction)
            sets = [points[raw[k]['indices']] for k in (i,j)]
            near = [np.linalg.norm((p-origin)-np.outer((p-origin)@line,line),axis=1) for p in sets]
            spans = [((p-origin)@line) for p in sets]
            support = bool(all(float(np.min(d)) < .25 for d in near)
                           and min(float(v.max()) for v in spans)-max(float(v.min()) for v in spans) > .10)
        relations.append({'plane_i':i,'plane_j':j,'normal_angle_deg':angle,
                          'intersection_supported_by_observed_extents':support,
                          'dihedral_acute_deg':angle, 'orthogonal_evidence': abs(angle-90)<3.5,
                          'intersection_direction':unit(direction).tolist() if origin is not None else None,
                          'intersection_origin':origin.tolist() if origin is not None else None,
                          'regularization_applied':False})
    reasons = []
    if not upstream_verified: reasons.append('UPSTREAM_GEOMETRY_UNVERIFIED')
    if not metric_established: reasons.append('SCALE_UNOBSERVABLE')
    if not trusted_gravity: reasons.append('GRAVITY_UNAVAILABLE_OR_UNTRUSTED')
    if not len(centers): reasons.append('CAMERA_POSES_UNAVAILABLE')
    if floor is None: reasons.append('FLOOR_NOT_ESTABLISHED')
    gravity_floor_inconsistent = bool(floor and trusted_gravity and floor['gravity_or_prior_alignment_deg'] > 1.)
    if gravity_floor_inconsistent: reasons.append('FLOOR_NOT_HORIZONTAL_IN_GRAVITY_FRAME')
    if len(wall_ids)<2: reasons.append('INSUFFICIENT_WALL_SUPPORT')
    if floor_id is not None and any(not next((r['intersection_supported_by_observed_extents'] for r in relations if {r['plane_i'],r['plane_j']}=={floor_id,w}),False) for w in wall_ids):
        reasons.append('FLOOR_WALL_INTERSECTION_UNSUPPORTED')
    relevant = ([floor_id] if floor_id is not None else [])+wall_ids
    if not relevant or any(not evidence[i]['multi_view_support_established'] for i in relevant): reasons.append('STRUCTURAL_VIEW_COVERAGE_UNKNOWN')
    R, axis, angle = vector_rotation(up, [0,1,0])
    # Gravity supplies the world orientation; a fitted floor must agree with it.
    # Without gravity, a tentative floor rotation is diagnostic only.
    if not trusted_gravity and floor is not None:
        R,axis,angle = vector_rotation(floor['normalized_normal'], [0,1,0])
    review = (already_aligned and angle>1) or (not trusted_gravity and angle>cfg.max_leveling_review_deg)
    if review: reasons.append('LARGE_OR_REPEATED_LEVELING_REQUIRES_REVIEW')
    apply = floor is not None and not review and not gravity_floor_inconsistent
    if not apply: R = np.eye(3)
    translation = np.zeros(3)
    if apply:
        aligned_plane = transform_plane(floor['plane_equation'],R,np.zeros(3))
        # Offset the actual fitted plane, not a cloud percentile.
        translation[1] = aligned_plane[3]/aligned_plane[1]
    aligned = points @ R.T + translation
    aligned_poses = [transform_pose(p,R,translation) for p in poses]
    planes_after = [transform_plane(e['plane_equation'],R,translation).tolist() for e in evidence]
    ceilings = [e for e in evidence if e['classification']=='CEILING_CANDIDATE' and not e['rejection_reasons']]
    ceiling_height = None
    if floor and ceilings and trusted_gravity:
        ceiling_height = float(min(np.asarray(e['centroid'])@up for e in ceilings)-np.asarray(floor['centroid'])@up)
    stages = [dimension_record(points,'before_leveling'), dimension_record(points @ R.T,'after_leveling',frame='aligned_world'), dimension_record(aligned,'after_floor_grounding',frame='aligned_world')]
    stages.append(dimension_record(aligned,'after_structural_regularization',frame='aligned_world'))
    return {'status':'PASS' if not reasons else 'DEGRADED', 'rejection_reasons':reasons,
            'configuration':asdict(cfg), 'planes':evidence, 'relations':relations,
            'floor_plane_index':floor_id,'wall_plane_indices':wall_ids,
            'rotation':R, 'translation':translation,'aligned_points':aligned,'aligned_poses':aligned_poses,
            'aligned_planes':planes_after,'candidate_planes':raw,
            'floor_alignment':{'floor_normal_before':floor['normalized_normal'] if floor else None,
                'target_up':[0,1,0], 'orientation_source':'TRUSTED_GRAVITY' if trusted_gravity else 'UNVERIFIED_GEOMETRIC_PRIOR',
                'rotation_axis':axis.tolist(), 'requested_rotation_angle_deg':angle,
                'applied_rotation_angle_deg':angle if apply else 0., 'rotation_matrix':R.tolist(),
                'rotation_determinant':float(np.linalg.det(R)), 'diagnostic_review_required':review,
                'floor_normal_after':planes_after[floor_id][:3] if floor else None,
                'gravity_alignment_residual_deg':float(np.degrees(np.arccos(np.clip((R@up) @ np.array([0,1,0]),-1,1)))) if trusted_gravity else None,
                'floor_grounding_applied':apply,'floor_plane_after':planes_after[floor_id] if floor else None},
            'dimensions':{'stages':stages,'changes':[dimension_change(stages[0],stages[1],rigid_rotation=True),dimension_change(stages[1],stages[2]),dimension_change(stages[2],stages[3])], 'structural_regularization':'NONE; nonorthogonal geometry preserved',
                          'room_ceiling_height_m':ceiling_height if metric_established else None,
                          'ceiling_status':'OBSERVED_PLANES' if ceiling_height is not None else 'UNKNOWN',
                          'units':'meters' if metric_established else 'UNVERIFIED_INPUT_UNITS'}}


def write_ply(path, points, colors=None):
    p = np.asarray(points).reshape(-1,3)
    colors = np.tile([160,160,160], (len(p),1)) if colors is None else np.asarray(colors).astype(int)
    with Path(path).open('w') as f:
        f.write(f'ply\nformat ascii 1.0\nelement vertex {len(p)}\nproperty float x\nproperty float y\nproperty float z\nproperty uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n')
        for xyz,rgb in zip(p,colors): f.write(' '.join(map(str,xyz.tolist()+rgb.tolist()))+'\n')


def coordinate_registry(units='UNVERIFIED_INPUT_UNITS'):
    return {
        'ios_arkit_camera': {'handedness':'right','up':'+Y','forward':'-Z','transform_direction':'camera_to_world', 'translation_units':'meters_if_validated_ARKit','rotation_representation':'4x4 matrix', 'camera_basis_to_opencv':[[1,0,0],[0,-1,0],[0,0,-1]]},
        'opencv_camera': {'handedness':'right','up':'-Y','forward':'+Z','transform_direction':'world_to_camera','translation_units':units,'rotation_representation':'R 3x3 and t 3-vector'},
        'depth_backprojection': {'handedness':'right','up':'-Y','forward':'+Z','transform_direction':'optical_axis_Z_times_inverse_K','translation_units':units,'rotation_representation':'camera-local; no world rotation'},
        'sfm_world': {'handedness':'right','up':'UNOBSERVED_without_gravity','forward':'gauge-dependent','transform_direction':'world_to_camera_extrinsics','translation_units':units,'rotation_representation':'R 3x3'},
        'point_cloud_fusion': {'handedness':'right','up':'same_as_input_world','forward':'same_as_input_world','transform_direction':'inverse_extrinsic_camera_to_world','translation_units':units,'rotation_representation':'R.T'},
        'legacy_plane_classifier_default': {'handedness':'right','up':'+Z_unless_explicit_up_vector_supplied','forward':'caller_defined','transform_direction':'no_conversion_inside_classifier','translation_units':units,'rotation_representation':'plane_normals_in_caller_frame'},
        'structural_geometry': {'handedness':'right','up':'+Y_after_verified_alignment','forward':'not_yaw_regularized','transform_direction':'q = A*x + b','translation_units':units,'rotation_representation':'single_active_3x3_rotation'},
        'glb_gltf': {'handedness':'right','up':'+Y','forward':'glTF_camera_local_-Z','transform_direction':'same_aligned_world_no_extra_rotation','translation_units':units,'rotation_representation':'baked_vertex_positions_identity_node_transform'}
    }


def export_structure(result, points, output, frame_metadata=None):
    """Preview triangulates only local observed support, with gaps preserved."""
    from core.packaging.glb_exporter import GLBExporter
    out=Path(output); out.mkdir(parents=True,exist_ok=True)
    R,t=result['rotation'],result['translation']
    frames = coordinate_registry(result['dimensions']['units'])
    frames.update(frame_metadata or {})
    frames.update({'output':{'handedness':'right','up':'+Y','forward':'camera-dependent; glTF camera looks -Z','transform_direction':'input_world_to_output_world','translation_units':result['dimensions']['units'],'rotation_representation':'3x3 active matrix'},
                   'status':result['status']})
    records={'coordinate_frames.json':frames,'structural_planes.json':{'planes':result['planes'],'relations':result['relations'],'aligned_planes':result['aligned_planes'],'status':result['status'],'rejection_reasons':result['rejection_reasons']},
             'floor_alignment_report.json':result['floor_alignment'],
             'world_transform.json':{'rotation':R.tolist(),'translation':t.tolist(),'scale':1.,'direction':'input_world_to_output_world','equation':'q = R*x + t','status':result['status']},
             'room_dimensions_by_stage.json':result['dimensions']}
    for name,value in records.items(): (out/name).write_text(json.dumps(value,indent=2,allow_nan=False))
    colors=np.tile([110,110,110],(len(points),1)); palette=[[210,150,50],[70,150,190],[170,100,190],[80,170,110]]
    verts,faces,mesh_colors=[],[],[]
    for i,(candidate,e) in enumerate(zip(result['candidate_planes'],result['planes'])):
        indices=candidate['indices']; color=np.array(palette[i%len(palette)])
        colors[indices]=color
        if e['rejection_reasons']: continue
        p=result['aligned_points'][indices]
        if len(p)>3000: p=p[np.linspace(0,len(p)-1,3000,dtype=int)]
        center=p.mean(axis=0); _,_,V=np.linalg.svd(p-center,full_matrices=False)
        uv=(p-center)@V[:2].T
        try:
            triangles=Delaunay(uv).simplices
        except Exception: continue
        edge=np.maximum.reduce([np.linalg.norm(p[triangles[:,a]]-p[triangles[:,b]],axis=1) for a,b in [(0,1),(1,2),(2,0)]])
        triangles=triangles[edge<.40]
        faces.extend((triangles+len(verts)).tolist()); verts.extend(p.tolist()); mesh_colors.extend(np.tile(color/255,(len(p),1)).tolist())
    write_ply(out/'plane_inlier_visualization.ply',result['aligned_points'],colors)
    centers=[p['C'] for p in result['aligned_poses']]
    write_ply(out/'aligned_camera_trajectory.ply',centers)
    write_ply(out/'before_alignment.ply',points,colors)
    if faces:
        GLBExporter.export(np.asarray(verts),np.asarray(faces),output_path=str(out/'structural_geometry_preview.glb'),mesh_name='DEGRADED_observed_plane_support' if result['status']!='PASS' else 'ObservedPlaneSupport',colors=np.asarray(mesh_colors))
    else:
        # Valid empty glTF scene, explicitly labelled; no invented room geometry.
        import struct
        data=json.dumps({'asset':{'version':'2.0','extras':{'status':'DEGRADED','reason':'NO_OBSERVED_TRIANGLES'}},'scene':0,'scenes':[{}]}).encode()
        data+=b' '*((-len(data))%4)
        (out/'structural_geometry_preview.glb').write_bytes(struct.pack('<4sII',b'glTF',2,20+len(data))+struct.pack('<I4s',len(data),b'JSON')+data)
    return records
