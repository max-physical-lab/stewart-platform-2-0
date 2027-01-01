// This machine's waits (the hands, the Pitcher, the thrown ball), beside hwc's (hwc/control/policy.js, whose `after` and
// `every` start them). ms unless the name says s.
export const timing = Object.freeze({
  // the disturb gesture: the hold that charges a full hit (s), and a hit's ring fade (ms)
  disturb: Object.freeze({ chargeS: 1.2, pulseMs: 450 }),
  // the trail of a thrown ball: the path kept (s)
  trail: Object.freeze({ spanS: 1 }),
  // the aim preview: asked at most this often while a slider moves (the host solves it: ~10–300 ms)
  pitcher: Object.freeze({ preview: 120 }),
  // the gesture: the host stream at most every send, repeated every beat while the hand rests (the host's TTL is 1 s)
  gesture: Object.freeze({ send: 33, beat: 200 }),
});
