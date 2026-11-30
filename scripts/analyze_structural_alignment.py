#!/usr/bin/env python3
"""Phase 4 diagnostics for observed clouds. Cached prior geometry is never certified."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import numpy as np
from core.structure.world_alignment import analyze_structure, export_structure, StructureConfig, dimension_record, dimension_change
from core.reconstruction.native_runtime import load_open3d


def main():
    parser=argparse.ArgumentParser(__doc__)
    parser.add_argument('--points',required=True)
    parser.add_argument('--poses')
    parser.add_argument('--output',required=True)
    parser.add_argument('--gravity-up',type=float,nargs=3)
    parser.add_argument('--prior-up',type=float,nargs=3,default=[0,1,0])
    parser.add_argument('--already-aligned',action='store_true')
    parser.add_argument('--historical-run',help='Directory for comparing archived height/plane reports')
    args=parser.parse_args()
    o3d=load_open3d()
    cloud=o3d.io.read_point_cloud(args.points)
    points=np.asarray(cloud.points)
    poses=[]; omitted=[]
    if args.poses:
        data=json.loads(Path(args.poses).read_text())
        if isinstance(data,dict): data=data.get('poses',data.get('camera_poses',[]))
        for i,p in enumerate(data):
            if not isinstance(p,dict) or not p.get('is_tracked',True): omitted.append(i); continue
            R=p.get('R',p.get('rotation_matrix')); t=p.get('t',p.get('translation_vector_m'))
            if R is None or t is None: omitted.append(i); continue
            poses.append({'R':np.asarray(R),'t':np.asarray(t)})
    result=analyze_structure(points,poses,gravity_up=args.gravity_up,prior_up=args.prior_up,already_aligned=args.already_aligned)
    out=Path(args.output)
    export_structure(result,points,out,{'input_provenance':{'point_cloud':str(Path(args.points).resolve()),'type':'cached_prior_reconstruction_unverified','omitted_pose_indices':omitted}})
    history=[]
    if args.historical_run:
        base=Path(args.historical_run)
        for file,stage in [('10_dense_pointcloud/dense_pointcloud.ply','cached_after_legacy_leveling'),('14_mesh/tsdf_mesh.ply','after_mesh_generation'),('mesh.ply','final_exported_mesh')]:
            p=base/file
            if p.exists():
                if 'mesh' in stage:
                    mesh=o3d.io.read_triangle_mesh(str(p)); pts=np.asarray(mesh.vertices)
                else:
                    pts=np.asarray(o3d.io.read_point_cloud(str(p)).points)
                if len(pts): history.append(dimension_record(pts,stage,subset=file,frame='legacy_output_frame_unverified'))
        legacy=base/'architectural_planes.json'
        if legacy.exists():
            record=json.loads(legacy.read_text())
            for key in ['floor_plane','corner_direction']:
                if key in record:
                    n=np.asarray(record[key][:3]); angle=float(np.degrees(np.arccos(np.clip(abs(n[1])/np.linalg.norm(n),0,1))))
                    record[key+'_deviation_from_assumed_Y_up_deg']=angle
            (out/'legacy_plane_audit.json').write_text(json.dumps(record,indent=2))
    result['dimensions']['historical_observed_stages']=history
    result['dimensions']['historical_comparisons']=[dimension_change(a,b) for a,b in zip(history,history[1:])]
    result['dimensions']['historical_claims']={'reported_leveling_deg':[73.34,74.29],'reported_height_before_m':[1.97,2.02],'reported_final_height_m':1.58,'verification':'UNCONFIRMED: these exact values require matching run provenance; archived clouds are already transformed and cannot recover an unrecorded input frame.'}
    (out/'room_dimensions_by_stage.json').write_text(json.dumps(result['dimensions'],indent=2,allow_nan=False))
    (out/'structural_validation.json').write_text(json.dumps({'status':result['status'],'rejection_reasons':result['rejection_reasons'],'point_count':len(points),'candidate_plane_count':len(result['planes']),'floor_plane_index':result['floor_plane_index'],'wall_plane_indices':result['wall_plane_indices'],'capture_acceptance':'UNVERIFIED'},indent=2))
    # Scientific before/after views of the actual observed data; no room completion.
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    chosen=np.linspace(0,len(points)-1,min(8000,len(points)),dtype=int)
    fig=plt.figure(figsize=(13,6))
    for side,(p,label) in enumerate([(points,'Before: archived input world'),(result['aligned_points'],'After: diagnostic alignment')],1):
        ax=fig.add_subplot(1,2,side,projection='3d')
        colors=np.full(len(points),-1)
        for i,c in enumerate(result['candidate_planes']): colors[c['indices']]=i
        ax.scatter(*p[chosen][:,[0,2,1]].T,c=colors[chosen],s=.4,cmap='tab10')
        centers=np.asarray([(-np.asarray(q['R']).T@np.asarray(q['t']).reshape(3)) for q in poses]) if side==1 else np.asarray([q['C'] for q in result['aligned_poses']])
        if len(centers): ax.plot(*centers[:,[0,2,1]].T,color='black',label='Estimated cameras')
        origin=np.median(p,axis=0)
        for vector,color in zip(np.eye(3),['red','green','blue']): ax.quiver(*origin[[0,2,1]],*vector[[0,2,1]],length=.5,color=color)
        ax.set(xlabel='X (unverified input units)',ylabel='Z (unverified input units)',zlabel='Y up (unverified input units)',title=label)
        extent=np.ptp(p,axis=0); ax.set_box_aspect(np.maximum(extent[[0,2,1]],.01))
    fig.suptitle('DEGRADED: observed plane candidates; no floor established; identity transform retained')
    fig.tight_layout(); fig.savefig(out/'before_after_structural_alignment.png',dpi=160); plt.close(fig)
    print(json.dumps({'status':result['status'],'rejection_reasons':result['rejection_reasons'],'planes':len(result['planes']),'output':str(out)},indent=2))

if __name__=='__main__':main()
