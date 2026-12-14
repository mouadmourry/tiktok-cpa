// Receives AdBlueMedia's postback and forwards it to CPAlead
// ONLY for the TikTok iOS offer, so CPAlead never charges for other offers.
//
// AdBlueMedia postback URL to save (replace YOUR-SITE and the key):
//   https://YOUR-SITE.vercel.app/api/postback?key=SECRET_KEY&offer={offer_id}&s1={s1}&lead={lead_id}&payout={payout}

const SECRET_KEY = process.env.SECRET_KEY;
const TIKTOK_OFFER_ID = process.env.OFFER_ID || 'f0J824FAvxljDjE';
// CPAlead advertiser postback; {click_id} is replaced with s1.
const CPALEAD_POSTBACK = process.env.CPALEAD_POSTBACK || '';

const seen = new Set(); // ignores AdBlueMedia retries while the function stays warm

module.exports = async (req, res) => {
  const { key, offer, s1, lead } = req.query || {};

  if (!SECRET_KEY || key !== SECRET_KEY) return res.status(403).send('forbidden');
  if (!s1) return res.status(200).send('ignored: no s1');
  if (offer !== TIKTOK_OFFER_ID) return res.status(200).send('ignored: other offer');
  if (!CPALEAD_POSTBACK) return res.status(200).send('ignored: CPALEAD_POSTBACK not set');
  if (lead && seen.has(lead)) return res.status(200).send('ignored: duplicate');

  const url = CPALEAD_POSTBACK.replace('{click_id}', encodeURIComponent(s1));
  try {
    const r = await fetch(url);
    if (lead) seen.add(lead);
    return res.status(200).send('forwarded ' + r.status);
  } catch (e) {
    // 5xx makes AdBlueMedia retry up to 3 times
    return res.status(502).send('forward failed');
  }
};
