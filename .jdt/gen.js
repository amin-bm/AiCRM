const J = require('D:/AICRM/AiCRM/static/js/jalali-date.js');
const out = [];
const start = Date.UTC(1950, 0, 1), end = Date.UTC(2060, 11, 31);
for (let t = start; t <= end; t += 17 * 86400000) {
  const d = new Date(t);
  const j = J.gregorianToJalali(d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate());
  out.push(['g', d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate(), j.jy, j.jm, j.jd]);
}
for (let jy = 1300; jy <= 1460; jy++) {
  for (let t = 0; t < 366 * 11; t += 11) {
    const jm = Math.min(12, Math.floor(t / 31) + 1);
    const jd = (t % 31) + 1;
    if (jd > J.jalaliMonthLength(jy, jm)) continue;
    const g = J.jalaliToGregorian(jy, jm, jd);
    out.push(['j', jy, jm, jd, g.getUTCFullYear(), g.getUTCMonth() + 1, g.getUTCDate()]);
  }
}
for (let jy = 1300; jy <= 1460; jy++) out.push(['l', jy, J.jalaliMonthLength(jy, 12)]);
console.log(JSON.stringify(out));
