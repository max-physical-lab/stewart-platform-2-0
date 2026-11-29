import sys
from pathlib import Path
import numpy as np, trimesh
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from twin.fat import overhang  # noqa: E402
from twin.outer import outer  # noqa: E402
corners = np.array([[x, y, z] for x in (0, 10) for y in (0, 10) for z in (0, 10)], float)
faces = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6],[0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]], int)
m = trimesh.Trimesh(corners, faces, process=False); print('watertight', m.is_watertight, 'volume', m.volume)
left = np.array([[x, y, z] for x in (0, 5) for y in (0, 10) for z in (0, 10)], float)
g = outer(left, 0.2, 0.1); print('overhang', overhang(g, corners, faces))
print('grown', np.round(g.min(0), 3).tolist(), np.round(g.max(0), 3).tolist())
mesh = trimesh.Trimesh(corners, faces, process=False)
pts = np.array([[5.0, 5.0, 5.0], [5.2, 5.0, 5.0], [1.0, 1.0, 1.0], [-0.2, 5, 5], [5.2, 10.2, 10.2], [12, 5, 5]])
print('contains', mesh.contains(pts).tolist())
from twin.fat import surface_points  # noqa: E402
from scipy.spatial import ConvexHull  # noqa: E402
h = ConvexHull(g); s = surface_points(g, h.simplices); c = mesh.contains(s)
print('samples', len(s), 'inside', int(c.sum()), 'outside', int((~c).sum()))
from scipy.spatial import KDTree  # noqa: E402
d, _ = KDTree(surface_points(corners, faces)).query(s[~c]); i = int(np.argmax(d)); print('worst outside', np.round(s[~c][i], 2).tolist(), round(float(d[i]), 3))
