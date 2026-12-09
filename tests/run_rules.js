// Offline test: runs the real code from both n8n workflows (fake carrier + alert rules) without n8n, Supabase or Claude.
// Usage: node tests/run_rules.js
const fs = require('fs'), path = require('path');
const load = f => JSON.parse(fs.readFileSync(path.join(__dirname, '../n8n', f), 'utf8'));
const mockJs = load('Mock_Carrier_API_workflow.json').nodes.find(n => n.name === 'Carrier data (fake)').parameters.jsCode;
const carrier = awb => new Function('$json', mockJs)({ query: { awb } })[0].json;
const rulesJs = load('Shipment_Tracking_Alerts_workflow.json').nodes.find(n => n.name === 'Check rules').parameters.jsCode;
const checkShipment = new Function(rulesJs.slice(rulesJs.indexOf('// --- rules (start) ---'), rulesJs.indexOf('// --- rules (end) ---')) + '; return checkShipment;')();

// the demo shipments from sql/01_tracking.sql (promised dates relative to now)
const now = Date.now(), d = n => new Date(now + n * 86400e3).toISOString();
const ships = [
  ['999-48100124', 'FRA', d(2)], ['999-48100231', 'DXB', d(1)], ['999-48100345', 'LHR', d(1)], ['999-48100452', 'FRA', d(1)],
  ['999-48100566', 'CDG', d(1)], ['999-48100603', 'AMS', d(2)], ['999-48100710', 'IST', d(2)],
].map(([awb, destination, promised_delivery]) => ({ awb, origin: 'GYD', destination, promised_delivery, status: 'booked', closed: false }));
const cfg = { no_movement_hours: 24, delay_tolerance_hours: 2 };

// what an experienced agent would flag for each shipment
const expected = {
  '999-48100124': [],
  '999-48100231': ['delivered'],
  '999-48100345': ['exception:critical'],
  '999-48100452': ['exception:warning', 'delay'],
  '999-48100566': ['no_movement'],
  '999-48100603': ['exception:critical'],
  '999-48100710': ['not_found'],
};
let failed = 0, total = 0;
const run = t => ships.map(s => ({ s, r: checkShipment(s, carrier(s.awb), cfg, t) }));
for (const { s, r } of run(now)) {
  const got = r.alerts.map(a => a.alert_type === 'exception' ? `exception:${a.severity}` : a.alert_type).sort();
  const ok = JSON.stringify(got) === JSON.stringify([...expected[s.awb]].sort());
  if (!ok) failed++;
  total += r.alerts.length;
  console.log(`${ok ? 'PASS' : 'FAIL'} ${s.awb} -> ${got.join(', ') || 'no alert'}`);
  for (const a of r.alerts) console.log(`     ${a.severity}: ${a.message}`);
}
// the same situation 30 minutes later must give the same alert keys (so the database blocks duplicates)
const keys = rs => rs.flatMap(({ r }) => r.alerts.map(a => `${a.awb}|${a.alert_type}|${a.alert_key}`)).sort().join('\n');
const stable = keys(run(now)) === keys(run(now + 30 * 60e3));
console.log(`${stable ? 'PASS' : 'FAIL'} alert keys are the same on the next run (no duplicate alerts)`);
if (!stable) failed++;
// delivered shipment is closed, the others stay open
const closed = run(now).filter(({ r }) => r.update.closed).map(({ s }) => s.awb);
const closedOk = closed.join() === '999-48100231';
console.log(`${closedOk ? 'PASS' : 'FAIL'} only the delivered shipment is closed (${closed.join(', ')})`);
if (!closedOk) failed++;
console.log(`\n${total} alerts in total. ${failed ? failed + ' FAILED' : 'All tests passed.'}`);
process.exit(failed ? 1 : 0);
