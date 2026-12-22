// The model file holds the parts where the CAD left them, which is no pose of the machine: its legs meet nothing. The canvas stays
// hidden until a pose is drawn, so a page still waiting for its host shows no machine rather than a broken one.

/** `drawn` (hwc attachRobot's handle), its canvas hidden until its first place() or show(). */
export function unveilOnFirstPose(drawn, canvas) {
  canvas.style.visibility = 'hidden';
  for (const way of ['place', 'show']) {
    const draw = drawn[way];
    drawn[way] = (...a) => {
      draw(...a);
      canvas.style.visibility = '';
    };
  }
  return drawn;
}
