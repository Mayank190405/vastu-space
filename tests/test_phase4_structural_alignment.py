import tempfile
import unittest
from pathlib import Path
import numpy as np
from core.structure.world_alignment import (vector_rotation, transform_plane, transform_pose,
    analyze_structure, StructureConfig, dimension_record, dimension_change, export_structure, fit_planes)


class StructureTests(unittest.TestCase):
    def setUp(self):
        a,b=np.meshgrid(np.linspace(0,3,22),np.linspace(0,2,18))
        floor=np.c_[a.ravel(),np.zeros(a.size),b.ravel()]
        a,b=np.meshgrid(np.linspace(0,2.5,20),np.linspace(0,2,18))
        wall1=np.c_[np.zeros(a.size),a.ravel(),b.ravel()]
        a,b=np.meshgrid(np.linspace(0,3,22),np.linspace(0,2.5,20))
        wall2=np.c_[a.ravel(),b.ravel(),np.zeros(a.size)]
        self.points=np.vstack([floor,wall1,wall2])
        starts=np.cumsum([0,len(floor),len(wall1),len(wall2)])
        self.candidates=[{'equation':np.array(eq,dtype=float),'indices':np.arange(starts[i],starts[i+1])} for i,eq in enumerate([[0,1,0,0],[1,0,0,0],[0,0,1,0]])]
        self.views=[[0,1] for _ in self.points]
        self.pose={'R':np.eye(3),'t':np.array([-1.,-1.4,-1.])}

    def analyze(self, points=None, candidates=None, **kw):
        return analyze_structure(self.points if points is None else points, [self.pose],
            gravity_up=kw.pop('gravity_up',[0,1,0]),candidates=self.candidates if candidates is None else candidates,
            upstream_verified=True,metric_established=True,point_view_ids=self.views,**kw)

    def test_01_aligned_room(self):
        r=self.analyze()
        self.assertEqual(r['status'],'PASS')
        self.assertAlmostEqual(r['floor_alignment']['applied_rotation_angle_deg'],0.)

    def rotated(self,degrees):
        R,_,_=vector_rotation([0,1,0],[np.sin(np.radians(degrees)),np.cos(np.radians(degrees)),0])
        pts=self.points@R.T
        candidates=[{'equation':transform_plane(p['equation'],R,np.zeros(3)),'indices':p['indices']} for p in self.candidates]
        pose=transform_pose(self.pose,R,np.zeros(3))
        return analyze_structure(pts,[pose],gravity_up=R@np.array([0,1,0]), candidates=candidates,
            upstream_verified=True,metric_established=True,point_view_ids=self.views)

    def test_02_known_15_degree_tilt(self):
        r=self.rotated(15)
        self.assertAlmostEqual(r['floor_alignment']['applied_rotation_angle_deg'],15.)
        np.testing.assert_allclose(r['aligned_points'],self.points,atol=1e-12)

    def test_03_known_75_degree_frame_rotation(self):
        r=self.rotated(75)
        self.assertEqual(r['status'],'PASS')
        self.assertAlmostEqual(r['floor_alignment']['applied_rotation_angle_deg'],75.)
        np.testing.assert_allclose(r['aligned_points'],self.points,atol=1e-12)

    def test_04_downward_normal_and_antiparallel_vectors(self):
        candidates=[dict(p) for p in self.candidates]
        candidates[0]['equation']=-candidates[0]['equation']
        r=self.analyze(candidates=candidates)
        self.assertEqual(r['status'],'PASS')
        R,_,a=vector_rotation([0,-1,0],[0,1,0])
        np.testing.assert_allclose(R@np.array([0,-1,0]),[0,1,0])
        self.assertAlmostEqual(np.linalg.det(R),1.)
        self.assertAlmostEqual(a,180.)

    def test_05_wall_proposed_as_floor(self):
        r=self.analyze(candidates=self.candidates[1:])
        self.assertIsNone(r['floor_plane_index'])
        self.assertEqual(r['status'],'DEGRADED')
        self.assertFalse(r['floor_alignment']['floor_grounding_applied'])

    def test_06_perpendicular_walls(self):
        r=self.analyze()
        pair=next(p for p in r['relations'] if p['plane_i']==1 and p['plane_j']==2)
        self.assertAlmostEqual(pair['normal_angle_deg'],90.)
        self.assertTrue(pair['orthogonal_evidence'])

    def test_07_preserve_nonorthogonal_walls(self):
        points=self.points.copy(); indices=self.candidates[2]['indices']
        points[indices,2]=points[indices,0]*.5
        candidates=[dict(p) for p in self.candidates]
        candidates[2]['equation']=np.array([-.5,0,1,0])/np.sqrt(1.25)
        r=self.analyze(points,candidates)
        relation=next(p for p in r['relations'] if p['plane_i']==1 and p['plane_j']==2)
        self.assertAlmostEqual(relation['normal_angle_deg'],63.43494882)
        self.assertFalse(relation['regularization_applied'])
        np.testing.assert_allclose(r['aligned_points'],points)

    def test_08_missing_ceiling(self):
        r=self.analyze()
        self.assertIsNone(r['dimensions']['room_ceiling_height_m'])
        self.assertEqual(r['dimensions']['ceiling_status'],'UNKNOWN')

    def test_09_shared_transform_preserves_distances_and_angles(self):
        r=self.rotated(75)
        p=r['aligned_points']
        np.testing.assert_allclose(np.linalg.norm(p-p[100],axis=1),np.linalg.norm(self.points-self.points[100],axis=1),atol=1e-12)
        self.assertAlmostEqual(np.linalg.det(r['rotation']),1.)
        np.testing.assert_allclose(r['rotation'].T@r['rotation'],np.eye(3),atol=1e-12)

    def test_10_camera_reprojection_and_plane_invariance(self):
        R,_,_=vector_rotation([0,1,0],[.3,.9,.2]); t=np.array([2.,-4.,1.])
        p=np.array([[1.,2,4],[2,3,5]])
        q=p@R.T+t
        pose=transform_pose(self.pose,R,t)
        np.testing.assert_allclose(q@np.array(pose['R']).T+pose['t'],p@self.pose['R'].T+self.pose['t'])
        plane=transform_plane([0,1,0,-2],R,t)
        self.assertAlmostEqual(float(plane[:3]@q[0]+plane[3]),0.)

    def test_11_correct_grounding(self):
        offset=np.array([0,1.7,0]); pts=self.points+offset
        candidates=[{'equation':transform_plane(p['equation'],np.eye(3),offset),'indices':p['indices']} for p in self.candidates]
        r=analyze_structure(pts,gravity_up=[0,1,0],candidates=candidates,point_view_ids=self.views,upstream_verified=True,metric_established=True)
        np.testing.assert_allclose(r['aligned_points'],self.points,atol=1e-12)
        self.assertAlmostEqual(r['floor_alignment']['floor_plane_after'][3],0.)

    def test_12_unexplained_height_change(self):
        a=dimension_record(self.points,'a'); b=dimension_record(self.points*np.array([1,.8,1]),'b')
        self.assertTrue(dimension_change(a,b)['unexplained_change'])
        self.assertFalse(dimension_change(a,b,rigid_rotation=True)['unexplained_change'])

    def test_13_unknown_gravity_or_upstream_never_verifies(self):
        r=self.analyze(gravity_up=None)
        self.assertEqual(r['status'],'DEGRADED')
        self.assertIn('GRAVITY_UNAVAILABLE_OR_UNTRUSTED',r['rejection_reasons'])
        r=analyze_structure(self.points,candidates=self.candidates)
        self.assertIn('UPSTREAM_GEOMETRY_UNVERIFIED',r['rejection_reasons'])

    def test_14_repeated_large_leveling_requires_review(self):
        R,_,_=vector_rotation([0,1,0],[1,0,0])
        r=self.analyze(gravity_up=R@np.array([0,1,0]),already_aligned=True)
        self.assertTrue(r['floor_alignment']['diagnostic_review_required'])
        self.assertEqual(r['status'],'DEGRADED')
        self.assertFalse(r['floor_alignment']['floor_grounding_applied'])

    def test_15_ransac_and_all_diagnostic_exports(self):
        raw=fit_planes(self.points,StructureConfig(ransac_iterations=60))
        self.assertGreaterEqual(len(raw),3)
        r=self.analyze(candidates=raw)
        with tempfile.TemporaryDirectory() as d:
            export_structure(r,self.points,d)
            self.assertGreaterEqual(len(list(Path(d).iterdir())),9)
            self.assertEqual((Path(d)/'structural_geometry_preview.glb').read_bytes()[:4],b'glTF')

    def test_16_arkit_opencv_points_and_gravity_basis(self):
        from core.structure.world_alignment import coordinate_registry
        frames=coordinate_registry('meters')
        C=np.array(frames['ios_arkit_camera']['camera_basis_to_opencv'])
        np.testing.assert_allclose(C@np.array([0,0,-2]),[0,0,2])
        np.testing.assert_allclose(C@np.array([0,1,0]),[0,-1,0])
        self.assertAlmostEqual(np.linalg.det(C),1.)
        for name in ['ios_arkit_camera','opencv_camera','depth_backprojection','sfm_world','point_cloud_fusion','structural_geometry','glb_gltf']:
            for key in ['handedness','up','forward','transform_direction','translation_units','rotation_representation']:
                self.assertIn(key,frames[name])

if __name__=='__main__': unittest.main()
