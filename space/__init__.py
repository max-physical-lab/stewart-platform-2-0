"""The machine's geometry in Python: kinematics, exact-mesh collision and
(phase by phase) the motion space, replacing web/kin, web/collide and
web/motion so that Python owns every simulation duty and the pages only
render (docs/architecture.md).

  scene     web/assets: meshes from model.glb, catalog, rig
  kin, ik   pose -> joints: closed-form IK (numba kernels), batched over legs
  platform  the IK branch walked pose to pose; where every part is (slots)
  pairs     which part pairs can collide and what decides them
  tritri    triangle–triangle contact segments
  collide   check(): contacts and clearances on coal (exact BVH meshes)

MuJoCo (balance/) is the dynamics, with convex contact proxies; this is
the certification geometry: the motion space, the host's gate, the joint
tables, and the truth the proxies are checked against.
"""
