"""The meshes' tessellation tolerance, apart from the OCCT code that uses it
(twin/glb.py): space/ reads it without importing OCP."""

CHORD = 0.1  # mm: the tessellation's absolute chord error (relative=False): the true surface lies within it of the mesh
