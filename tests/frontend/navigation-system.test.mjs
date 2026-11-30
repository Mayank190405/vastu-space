import assert from 'node:assert/strict';
import test from 'node:test';
import fs from 'node:fs';
import ts from 'typescript';
import * as THREE from 'three';
const source = fs.readFileSync(new URL('../../src/components/viewer/services/NavigationSystem.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.ESNext } }).outputText.replace("from 'three'", `from '${import.meta.resolve('three')}'`);
const { NavigationSystem } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);
const node = (id, x, y = 0, z = 0, accessible = true) => ({ node_id: id, position_3d: [x,y,z], is_accessible: accessible });
const edge = (a,b,cost) => ({source_node:a,target_node:b,distance_m:cost});
function system(nodes, edges) { const s = new NavigationSystem(); s.loadNavMesh({nodes,edges}); return s; }
const v = (x,y=0,z=0) => new THREE.Vector3(x,y,z);
test('zero start cost expands and finds the cheapest graph route', () => {
 const s = system([node('a',0),node('b',100),node('c',2)], [edge('a','c',10),edge('a','b',1),edge('b','c',1)]);
 assert.deepEqual(s.findPath(v(0),v(2)).map(p=>p.x),[0,100,2]);
});
test('missing and disconnected graphs fail without a straight-line fallback', () => {
 assert.deepEqual(new NavigationSystem().findPath(v(0),v(2)),[]);
 assert.deepEqual(system([node('a',0),node('b',2)],[]).findPath(v(0),v(2)),[]);
});
test('preserves floor elevation and every graph endpoint without fabricated connectors', () => {
 const s=system([node('a',0,0,3),node('b',2,0,3)],[edge('a','b',2)]);
 assert.deepEqual(s.findPath(v(0.1,0,3),v(2.1,0,3)).map(p=>p.toArray()),[[0,0,3],[2,0,3]]);
});
test('inaccessible nodes and invalid edge costs cannot create a route', () => {
 const s=system([node('a',0),node('b',1,0,0,false),node('c',2)],[edge('a','b',1),edge('b','c',1),edge('a','c',-1)]);
 assert.deepEqual(s.findPath(v(0),v(2)),[]);
});
