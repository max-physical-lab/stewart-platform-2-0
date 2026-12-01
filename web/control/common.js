// Helpers the control page's modules share: the six legs' indices and the counts that go with them. Pure; no input handling (CLAUDE.md rule 6).
export const LEGS = [0, 1, 2, 3, 4, 5]; // the six legs, by index
export const JOINTS_PER_LEG = 6; // a leg's joints in the host's frame vector (crank … fork): six per leg, 36 for the platform
export const POSE_DOF = 6; // the platform pose's degrees of freedom: x, y, z, roll, pitch, yaw
