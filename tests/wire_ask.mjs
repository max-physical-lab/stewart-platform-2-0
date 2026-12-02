export const noAsk = ({ ask: _ask, ...m }) => m; // the wire's ask (web/control/proto/cmd.js) is stamped on each message cmd.run sends: a test that compares what was sent strips it
