// What Balance says while it follows a drop: {text, tone}, from the tracker's state (web/control/catch/track.js), null when nothing is
// followed. Pure. Tones: hwc/web/look/kinds.css .sys.
const VIEW = Object.freeze({
  falling: { text: 'falling', tone: 'hot' }, bouncing: { text: 'bouncing', tone: 'hot' }, catching: { text: 'catching', tone: 'hot' },
  settling: { text: 'settling', tone: 'cool' }, caught: { text: 'caught', tone: 'fine' }, lost: { text: 'ball lost', tone: 'alarm' },
});
export const catchStatus = (st) => VIEW[st.phase] ?? null;
