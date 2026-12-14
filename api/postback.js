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

const seen = new Set(); // ignores AdBlueMedia retries while the function stays warm

module.exports = async (req, res) => {
  const { key, offer, s1, lead } = req.query || {};

  if (!SECRET_KEY || key !== SECRET_KEY) return res.status(403).send('forbidden');
  if (!s1) return res.status(200).send('ignored: no s1');
  const target = OFFERS[offer];
  if (!target) return res.status(200).send('ignored: other offer');
  if (lead && seen.has(lead)) return res.status(200).send('ignored: duplicate');

  const url = target.replace('{click_id}', encodeURIComponent(s1));
  try {
    const r = await fetch(url);
    if (lead) seen.add(lead);
    return res.status(200).send('forwarded ' + r.status);
  } catch (e) {
    // 5xx makes AdBlueMedia retry up to 3 times
    return res.status(502).send('forward failed');
  }
};
