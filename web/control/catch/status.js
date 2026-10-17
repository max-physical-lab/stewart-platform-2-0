// What Balance mode says while it follows a drop (the "What's happening"
// status of the System panel: {text, tone, say}), from the tracker's state
// (catch/track.js). Pure: the panel only writes it. Tones: look/kinds.css .sys.
export function catchStatus(st, { settle_mm, height = null }) {
  switch (st.phase) {
    case 'falling': return { text: 'falling', tone: 'hot',
      say: height != null ? `dropped from ${height.toFixed(0)} mm; the camera sees it from below` : 'dropped' };
    case 'bouncing': return { text: 'bouncing', tone: 'hot', say: `${st.gap.toFixed(1)} mm above the plate` };
    case 'catching': return { text: 'catching', tone: 'hot',
      say: `${st.r.toFixed(1)} mm from the target; the balancer tilts the plate under it` };
    case 'settling': return { text: 'settling', tone: 'cool',
      say: `${st.r.toFixed(1)} mm from the target, within ${settle_mm} mm since ${st.settledAt.toFixed(2)} s` };
    case 'caught': return { text: 'caught', tone: 'fine',
      say: `settled ${st.settledAt.toFixed(2)} s after the drop; rests ${st.r.toFixed(2)} mm from the target` };
    case 'lost': return { text: 'lost', tone: 'alarm', say: 'the ball left the plate' };
    default: return null; // ready: nothing followed (the page's own words)
  }
}
