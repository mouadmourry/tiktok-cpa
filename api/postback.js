// Receives AdBlueMedia's postback and forwards it to CPAlead
// ONLY for the offers listed in OFFER_MAP, so CPAlead never charges for other offers.
//
// AdBlueMedia postback URL to save (replace YOUR-SITE and the key):
//   https://YOUR-SITE.vercel.app/api/postback?key=SECRET_KEY&offer={offer_id}&s1={s1}&lead={lead_id}&payout={payout}

const SECRET_KEY = process.env.SECRET_KEY;
// Which AdBlueMedia offer goes to which CPAlead postback ({click_id} is replaced with s1).
// OFFER_MAP is JSON: {"<adblue offer_id>": "<cpalead postback url>", ...}
const OFFERS = {};
try { Object.assign(OFFERS, JSON.parse(process.env.OFFER_MAP || '{}')); } catch (e) {}
if (process.env.CPALEAD_POSTBACK) OFFERS[process.env.OFFER_ID || 'f0J824FAvxljDjE'] = process.env.CPALEAD_POSTBACK;

// Phone notification for every lead (ntfy). Never blocks or breaks the forwarding.
const NAMES = {
  f0J6oZS9JFyjyCk: 'Swagbucks iOS US', f0J6oZRVNBvhbjY: 'Reco Social iOS US', f0J8il7NqdePywT: 'Reco Social 1 Game iOS US', f0J8qprKBEDasih: 'Scopex Android', f0J824FAvxljDjE: 'TikTok iOS',
  f0J6oZOsla5Q0Nq: 'Cleanfox Android US', f0J864UM7xpwEfZ: 'Cleanfox Android GB', f0J866VU13QgUrS: 'Cleanfox Android AT',
  f0J866ViVsL3bYg: 'Cleanfox Android IE', f0J863STMunKluF: 'Cleanfox Android FR',
  f0J6oZNN18Dw6r1: 'Cleanfox iOS US', f0J864UFZg8wLDs: 'Cleanfox iOS GB', f0J6oZ9bRAUIdyA: 'Cleanfox iOS DE',
  f0J866VOQUIm9VJ: 'Cleanfox iOS AT', f0J866VZi396Rgb: 'Cleanfox iOS IE', f0J863SNEzfzPV4: 'Cleanfox iOS FR',
  f0J6oYeFcivesXY: 'Avast Desktop GB',
  f0J6oYh5A5kf4M3: 'Avast Desktop BE',
  f0J6oYhDL64u2Gt: 'Avast Desktop DE',
  f0J7EbafvYwlYEB: 'Avast Desktop FI',
  f0J6oYeBaGuy2VI: 'Avast Desktop AU',
  f0J6oYh9DhtxBpM: 'Avast Desktop CA',
  f0J7EbaTj3EtxLy: 'Avast Desktop AT',
  f0J6oYhLsR0eqtD: 'Avast Desktop FR',
  f0J6oYbHlzve8MR: 'Avast Desktop SE',
  f0J6oYeNdk64MCA: 'Avast Desktop US',
  f0J6oYbLnbfQ7E8: 'Avast Desktop NL',
};
async function notify(title, message, tag, priority) {
  const topic = process.env.NTFY_TOPIC;
  if (!topic) return;
  try {
    await fetch('https://ntfy.sh', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ topic, title, message, tags: [tag], priority: priority || 3 }),
      signal: AbortSignal.timeout(3000),
    });
  } catch (e) {}
}

const seen = new Set(); // ignores AdBlueMedia retries while the function stays warm

module.exports = async (req, res) => {
  const { key, offer, s1, lead, payout } = req.query || {};

  if (!SECRET_KEY || key !== SECRET_KEY) return res.status(403).send('forbidden');
  if (!s1) return res.status(200).send('ignored: no s1');
  const target = OFFERS[offer];
  if (lead && seen.has(lead)) return res.status(200).send('ignored: duplicate');
  const amount = /^\d+(\.\d+)?$/.test(payout || '') ? '$' + Number(payout).toFixed(2) : '';
  if (!target) {
    if (lead) seen.add(lead);
    await notify(('Lead من عرض آخر ' + amount).trim(), 'هاد العرض ماشي ديال الكومبانيات ديالك، وما تصيفطاتش لـCPAlead. ID: ' + offer, 'grey_question');
    return res.status(200).send('ignored: other offer');
  }

  const url = target.replace('{click_id}', encodeURIComponent(s1));
  try {
    const r = await fetch(url);
    if (lead) seen.add(lead);
    const name = NAMES[offer] || offer;
    if (r.ok) await notify(('Lead جديدة ' + amount).trim(), name, 'moneybag');
    else await notify('CPAlead ما قبلاتش lead', name + ' (' + r.status + ')', 'warning', 4);
    return res.status(200).send('forwarded ' + r.status);
  } catch (e) {
    // 5xx makes AdBlueMedia retry up to 3 times
    return res.status(502).send('forward failed');
  }
};
