# Generates the two n8n workflows of Shipment Tracking Alerts (ASCII-only JSON):
#   n8n/Mock_Carrier_API_workflow.json       - fake airline tracking API (GET /webhook/mock-carrier/track?awb=...)
#   n8n/Shipment_Tracking_Alerts_workflow.json - every 30 min: open shipments -> carrier events -> rules -> new alerts -> Claude -> Telegram
import json, uuid, pathlib
here = pathlib.Path(__file__).parent

MOCK = r'''
// Fake carrier tracking data (Caspian Demo Airlines is fictional).
// Times are relative to "now", so the demo looks current on any day.
// Event codes follow the Cargo-IMP style used by airlines: RCS received, MAN manifested, DEP departed,
// ARR arrived, NFD consignee notified, DLV delivered, DIS discrepancy, OFLD offloaded, CUS customs hold.
const awb = String(($json.query || {}).awb || '').trim();
const H = 3600e3, now = Date.now();
const t = h => new Date(now + h * H).toISOString();   // h hours from now (negative = in the past)
const ev = (code, description, location, h, flight, remark) => ({ code, description, location, time: t(h), ...(flight ? { flight } : {}), ...(remark ? { remark } : {}) });
const data = {
  '999-48100124': { eta: t(26), events: [ev('RCS', 'Received from shipper', 'GYD', -20), ev('MAN', 'Manifested', 'GYD', -12, 'CD101'),
    ev('DEP', 'Departed', 'GYD', -10, 'CD101'), ev('ARR', 'Arrived', 'IST', -6, 'CD101'), ev('DEP', 'Departed', 'IST', -2, 'CD215')] },
  '999-48100231': { eta: t(-36), events: [ev('RCS', 'Received from shipper', 'GYD', -50), ev('DEP', 'Departed', 'GYD', -40, 'CD301'),
    ev('ARR', 'Arrived', 'DXB', -36, 'CD301'), ev('NFD', 'Consignee notified', 'DXB', -30), ev('DLV', 'Delivered to consignee', 'DXB', -3, null, 'Signed by A. Demo')] },
  '999-48100345': { eta: t(10), events: [ev('RCS', 'Received from shipper', 'GYD', -30), ev('DEP', 'Departed', 'GYD', -20, 'CD401'),
    ev('ARR', 'Arrived', 'LHR', -14, 'CD401'), ev('CUS', 'Held by customs', 'LHR', -8, null, 'Commercial invoice value missing')] },
  '999-48100452': { eta: t(52), events: [ev('RCS', 'Received from shipper', 'GYD', -26), ev('MAN', 'Manifested', 'GYD', -22, 'CD101'),
    ev('OFLD', 'Offloaded', 'GYD', -20, 'CD101', 'Aircraft weight restriction, rebooked on CD103'), ev('DEP', 'Departed', 'GYD', -2, 'CD103')] },
  '999-48100566': { eta: t(20), events: [ev('RCS', 'Received from shipper', 'GYD', -31)] },
  '999-48100603': { eta: t(-25), events: [ev('RCS', 'Received from shipper', 'GYD', -40), ev('DEP', 'Departed', 'GYD', -30, 'CD501'),
    ev('ARR', 'Arrived', 'AMS', -25, 'CD501'), ev('DIS', 'Discrepancy', 'AMS', -20, null, '1 of 3 pieces damaged: crushed corner, contents not checked yet')] },
};
if (!data[awb]) return [{ json: { awb, found: false, events: [] } }];
return [{ json: { awb, found: true, carrier: 'Caspian Demo Airlines (mock)', ...data[awb] } }];
'''

RULES = r'''
// Step 1: compare each shipment with the carrier's events and decide which alerts are needed.
// Every alert has a key without timestamps, so the next run produces the same key and the database
// can refuse the duplicate (the same alert is never sent twice).
// --- rules (start) ---
const EXCEPTIONS = {
  CUS:  { severity: 'critical', action: 'Send the missing document to the customs broker today and confirm when it is filed.' },
  DIS:  { severity: 'critical', action: 'Ask the handler for the damage report and photos, then inform the customer and the insurer.' },
  OFLD: { severity: 'warning',  action: 'Confirm the new flight with the airline and tell the customer.' },
};
const fmt = t => new Date(t).toISOString().slice(0, 16).replace('T', ' ') + ' UTC';
function checkShipment(s, c, cfg, now) {
  const alerts = [];
  const add = (alert_type, alert_key, severity, message, action) => alerts.push({ awb: s.awb, alert_type, alert_key, severity, message, action });
  const update = { ...s, last_checked_at: new Date(now).toISOString() };
  if (!c || c.found === false) {
    add('not_found', 'not_found', 'warning', 'The carrier has no tracking data for this AWB.', 'Check the AWB number with the booking team; it may be a typo.');
    return { update, alerts };
  }
  const events = (c.events || []).filter(e => e && e.code && e.time).sort((a, b) => new Date(a.time) - new Date(b.time));
  const last = events[events.length - 1];
  for (const e of events) {
    const x = EXCEPTIONS[e.code];
    if (x) add('exception', `${e.code}|${e.location || ''}|${e.flight || ''}`, x.severity,
      `${e.description || e.code} at ${e.location}${e.flight ? ' (flight ' + e.flight + ')' : ''}, ${fmt(e.time)}${e.remark ? ': ' + e.remark : ''}.`, x.action);
  }
  const dlv = events.filter(e => e.code === 'DLV').pop();
  if (dlv) add('delivered', 'DLV', 'info', `Delivered at ${dlv.location}, ${fmt(dlv.time)}${dlv.remark ? ' (' + dlv.remark + ')' : ''}.`, 'No action needed; the shipment is closed.');
  const promised = new Date(s.promised_delivery).getTime();
  const eta = c.eta ? new Date(c.eta).getTime() : null;
  if (!dlv && eta && eta > promised + cfg.delay_tolerance_hours * 3600e3) {
    add('delay', new Date(eta).toISOString().slice(0, 10), 'warning',
      `New ETA ${fmt(eta)} is ${Math.round((eta - promised) / 3600e3)} h later than promised (${fmt(promised)}).`, 'Tell the customer the new delivery time.');
  }
  if (!dlv && last) {
    const idle = (now - new Date(last.time).getTime()) / 3600e3;
    if (idle > cfg.no_movement_hours) add('no_movement', `${last.code}|${last.location}`, 'warning',
      `No movement for ${Math.floor(idle)} h. Last event: ${last.description || last.code} at ${last.location}, ${fmt(last.time)}.`,
      `Call the handler at ${last.location} and ask why the shipment has not moved.`);
  }
  if (last) Object.assign(update, { status: last.code, last_event_at: last.time, last_location: last.location });
  Object.assign(update, { carrier_eta: eta ? new Date(eta).toISOString() : null, closed: !!dlv });
  return { update, alerts };
}
// --- rules (end) ---
const cfg = $('Config (edit me)').first().json;
const now = Date.now();
const ships = $('Get open shipments').all().map(i => i.json).filter(s => s && s.awb);
const byAwb = {};
for (const i of $input.all()) if (i.json && i.json.awb) byAwb[i.json.awb] = i.json;
const updates = [], alerts = [];
let carrier_errors = 0;
for (const s of ships) {
  if (!byAwb[s.awb]) { carrier_errors++; continue; }          // carrier API down: try again next run
  const r = checkShipment(s, byAwb[s.awb], cfg, now);
  updates.push(r.update); alerts.push(...r.alerts);
}
return [{ json: { checked: ships.length, carrier_errors, updates, alerts, alert_rows: alerts.map(({ action, ...row }) => row) } }];
'''

PROMPT = r'''
// Step 2: the database returned only the alerts that are NEW (duplicates were ignored).
// Nothing new -> stop here, no message. Otherwise prepare the Claude request and a plain fallback text.
const fresh = $input.all().map(i => i.json).filter(a => a && a.awb && a.alert_type);
if (!fresh.length) return [];
const rules = $('Check rules').first().json;
const ships = Object.fromEntries($('Get open shipments').all().map(i => [i.json.awb, i.json]));
const rank = { critical: 0, warning: 1, info: 2 };
const items = fresh.map(a => {
  const s = ships[a.awb] || {};
  const full = rules.alerts.find(x => x.awb === a.awb && x.alert_type === a.alert_type && x.alert_key === a.alert_key) || {};
  return { severity: a.severity, awb: a.awb, route: `${s.origin}-${s.destination}`, customer_ref: s.customer_ref, alert: a.alert_type, what_happened: a.message, next_step: full.action || '' };
}).sort((x, y) => rank[x.severity] - rank[y.severity]);
const icon = { critical: '\u{1F534}', warning: '\u{1F7E0}', info: '\u{1F7E2}' };
const fallback = items.map(i => `${icon[i.severity]} ${i.awb} ${i.route} (${i.customer_ref})\n${i.what_happened}\nNext step: ${i.next_step}`).join('\n\n');
const cfg = $('Config (edit me)').first().json;
const prompt = `You write Telegram alerts for an air cargo export team. Turn the alerts below into one short message.
Rules:
- Group by shipment, most urgent first. Start each shipment with its colour dot (critical \u{1F534}, warning \u{1F7E0}, info \u{1F7E2}), AWB, route and customer reference on one line.
- Then say what happened in one or two plain sentences and end with "Next step:" and the action.
- Use only the facts given. Do not invent times, names or causes.
- Plain text only (no Markdown, no HTML). At most 1500 characters.

Alerts (JSON):
${JSON.stringify(items, null, 1)}`;
return [{ json: { count: items.length, fallback, llm_body: { model: cfg.claude_model, max_tokens: 2000, messages: [{ role: 'user', content: prompt }] } } }];
'''

FORMAT = r'''
// Step 3: use Claude's text; if Claude is not available, send the plain rule-based text instead (never silent).
const p = $('Build alert prompt').first().json;
const blocks = ($input.first().json.content || []);
const ai = (blocks.find(b => b.type === 'text') || {}).text || '';
const body = ai.trim() || p.fallback;
const text = `Shipment tracking: ${p.count} new alert${p.count === 1 ? '' : 's'}\n\n${body}`.slice(0, 4000);
return [{ json: { text, written_by: ai.trim() ? 'claude' : 'rules (fallback)', usage: $input.first().json.usage || null } }];
'''

def nid(): return str(uuid.uuid4())
def code(name, js): return {'parameters': {'jsCode': js.strip()}, 'id': nid(), 'name': name, 'type': 'n8n-nodes-base.code', 'typeVersion': 2, 'position': [0, 0]}
def http(name, url, cred=None, **extra):
    p = {'method': 'GET', 'url': url, 'options': {}}
    if cred: p.update(authentication='predefinedCredentialType', nodeCredentialType=cred)
    p.update(extra)
    return {'parameters': p, 'id': nid(), 'name': name, 'type': 'n8n-nodes-base.httpRequest', 'typeVersion': 4.2, 'position': [0, 0]}
def prefer(v): return {'sendHeaders': True, 'headerParameters': {'parameters': [{'name': 'Prefer', 'value': v}]}}
def chain(order): return {a: {'main': [[{'node': b, 'type': 'main', 'index': 0}]]} for a, b in zip(order, order[1:])}
def save(wf, fname):
    (here / fname).write_text(json.dumps(wf, indent=2, ensure_ascii=True)); print('written', fname, len(wf['nodes']), 'nodes')
CFG = "$('Config (edit me)').first().json"

# ---------- 1. Mock carrier API ----------
hook = {'parameters': {'path': 'mock-carrier/track', 'httpMethod': 'GET', 'responseMode': 'lastNode', 'responseData': 'firstEntryJson', 'options': {}},
        'id': nid(), 'name': 'Tracking request', 'type': 'n8n-nodes-base.webhook', 'typeVersion': 2, 'position': [0, 0], 'webhookId': '6f2d8b1a-3c47-4e95-a0b8-5d1e7c9f2a46'}
mock_nodes = [hook, code('Carrier data (fake)', MOCK)]
mock_nodes[1]['position'] = [260, 0]
save({'name': 'Mock Carrier API (demo)', 'id': 'TrackMockAPI0001', 'nodes': mock_nodes, 'connections': chain(['Tracking request', 'Carrier data (fake)']),
      'settings': {'executionOrder': 'v1'}, 'active': False}, 'Mock_Carrier_API_workflow.json')

# ---------- 2. Tracking alerts ----------
nodes = [
 {'parameters': {'rule': {'interval': [{'field': 'minutes', 'minutesInterval': 30}]}}, 'id': nid(), 'name': 'Every 30 minutes',
  'type': 'n8n-nodes-base.scheduleTrigger', 'typeVersion': 1.2, 'position': [0, 0]},
 {'parameters': {'path': 'tracking-check-now', 'httpMethod': 'GET', 'responseMode': 'onReceived', 'options': {}}, 'id': nid(), 'name': 'Check now (link)',
  'type': 'n8n-nodes-base.webhook', 'typeVersion': 2, 'position': [0, 0], 'webhookId': '9a4c1e7b-2f58-4d03-b6a9-8e3f0c5d7b12'},
 {'parameters': {'assignments': {'assignments': [
     {'id': nid(), 'name': 'supabase_url', 'value': 'https://YOUR-PROJECT-REF.supabase.co', 'type': 'string'},
     {'id': nid(), 'name': 'carrier_api_url', 'value': 'http://localhost:5678/webhook/mock-carrier/track', 'type': 'string'},
     {'id': nid(), 'name': 'telegram_chat_id', 'value': 'YOUR_TELEGRAM_CHAT_ID', 'type': 'string'},
     {'id': nid(), 'name': 'claude_model', 'value': 'claude-haiku-5-5', 'type': 'string'},
     {'id': nid(), 'name': 'no_movement_hours', 'value': 24, 'type': 'number'},
     {'id': nid(), 'name': 'delay_tolerance_hours', 'value': 2, 'type': 'number'}]}, 'options': {}},
  'id': nid(), 'name': 'Config (edit me)', 'type': 'n8n-nodes-base.set', 'typeVersion': 3.4, 'position': [0, 0]},
 http('Get open shipments', f"={{{{ {CFG}.supabase_url }}}}/rest/v1/tracked_shipments?closed=eq.false&order=awb", 'supabaseApi'),
 http('Ask carrier', f"={{{{ {CFG}.carrier_api_url }}}}?awb={{{{ encodeURIComponent($json.awb) }}}}"),
 code('Check rules', RULES),
 http('Update shipments', f"={{{{ {CFG}.supabase_url }}}}/rest/v1/tracked_shipments?on_conflict=awb", 'supabaseApi', method='POST',
      **prefer('resolution=merge-duplicates,return=minimal'), sendBody=True, specifyBody='json', jsonBody="={{ JSON.stringify($('Check rules').first().json.updates) }}"),
 http('Save new alerts', f"={{{{ {CFG}.supabase_url }}}}/rest/v1/tracking_alerts?on_conflict=awb,alert_type,alert_key", 'supabaseApi', method='POST',
      **prefer('resolution=ignore-duplicates,return=representation'), sendBody=True, specifyBody='json', jsonBody="={{ JSON.stringify($('Check rules').first().json.alert_rows) }}"),
 code('Build alert prompt', PROMPT),
 http('Ask Claude (write alert)', 'https://api.anthropic.com/v1/messages', 'anthropicApi', method='POST', sendHeaders=True,
      headerParameters={'parameters': [{'name': 'anthropic-version', 'value': '2023-06-01'}]},
      sendBody=True, specifyBody='json', jsonBody='={{ JSON.stringify($json.llm_body) }}', options={'timeout': 60000}),
 code('Format message', FORMAT),
 {'parameters': {'resource': 'message', 'operation': 'sendMessage', 'chatId': f"={{{{ {CFG}.telegram_chat_id }}}}",
                 'text': '={{ $json.text }}', 'additionalFields': {'appendAttribution': False}},
  'id': nid(), 'name': 'Send alert (Telegram)', 'type': 'n8n-nodes-base.telegram', 'typeVersion': 1.2, 'position': [0, 0]},
]
by = {n['name']: n for n in nodes}
order = ['Config (edit me)', 'Get open shipments', 'Ask carrier', 'Check rules', 'Update shipments', 'Save new alerts',
         'Build alert prompt', 'Ask Claude (write alert)', 'Format message', 'Send alert (Telegram)']
# layout: triggers on the left, the chain in rows of four (readable on a narrow screen)
by['Every 30 minutes']['position'] = [0, 0]; by['Check now (link)']['position'] = [0, 160]
for k, name in enumerate(order): by[name]['position'] = [260 + (k % 4) * 260, (k // 4) * 220]
by['Ask carrier'].update(onError='continueRegularOutput', retryOnFail=True, maxTries=2, waitBetweenTries=2000)     # one carrier failure must not stop the others
by['Ask Claude (write alert)'].update(onError='continueRegularOutput', retryOnFail=True, maxTries=3, waitBetweenTries=3000)  # Claude down -> rule-based text
by['Send alert (Telegram)'].update(retryOnFail=True, maxTries=3, waitBetweenTries=3000)
for n in ('Get open shipments', 'Update shipments', 'Save new alerts'): by[n].update(retryOnFail=True, maxTries=3, waitBetweenTries=3000)
conn = chain(order)
conn['Every 30 minutes'] = {'main': [[{'node': 'Config (edit me)', 'type': 'main', 'index': 0}]]}
conn['Check now (link)'] = {'main': [[{'node': 'Config (edit me)', 'type': 'main', 'index': 0}]]}
save({'name': 'Shipment Tracking Alerts', 'id': 'TrackAlerts00001', 'nodes': nodes, 'connections': conn,
      'settings': {'executionOrder': 'v1'}, 'active': False}, 'Shipment_Tracking_Alerts_workflow.json')
