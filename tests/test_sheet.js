'use strict';
const { execFileSync } = require('child_process');
const assert = require('assert');
const { makeEnv } = require('./gas_mock');
const env = makeEnv({ noCache: true });
const { doPost, setup, refreshNames, cleanupScreenshots } = env.fn;
const post = (o) => JSON.parse(doPost({ postData: { contents: JSON.stringify(o) } }).getContent());
const payload = (...a) => JSON.parse(execFileSync('python3', ['tests/make_payload.py', ...a]).toString());
const S = (n) => env.ss.getSheetByName(n);
let pass = 0; const ok = (name, cond) => { assert.ok(cond, name); pass++; console.log('PASS', name); };

console.log(setup());
ok('tabs created', ['Live', 'Daily', 'Employees', 'Settings', 'Report'].every((n) => S(n)) && !S('Sheet1'));
ok('cleanup trigger installed once', env.triggers.length === 1 && (setup(), env.triggers.length === 1));

ok('wrong key rejected', post({ key: 'nope', type: 'day', date: '2026-12-30' }).error === 'Unauthorized');
ok('bad date rejected', post({ key: 'test-secret-123456', type: 'day', date: '30-12-2026' }).error === 'Bad date');

const p1 = Object.assign(payload('Ravi Kumar', 'RAVI-LAPTOP', 'ravi'), { key: 'test-secret-123456' });
let r = post(p1);
ok('day accepted + settings returned', r.ok && r.settings.screenshots === true && r.settings.screenshot_minutes === 10);
let daily = S('Daily').rows();
ok('one Daily row', daily.length === 2);
const row = daily[1];
console.log('   Daily row:', JSON.stringify(row.slice(1, 17)));
ok('date serial 2026-12-30 (=46386, checked with Python)', row[1] === 46386);
ok('start 09:00 / end 11:01', Math.abs(row[5] - 540 / 1440) < 1e-9 && Math.abs(row[6] - 661 / 1440) < 1e-9);
ok('active 81m idle 55m break 40m on 136m', [row[7], row[8], row[9], row[10]].map((x) => Math.round(x * 1440)).join() === '81,55,40,136');
ok('activity 48%', row[12] === 0.48);
ok('top apps text', row[13] === 'Excel 0h 41m, Google Chrome 0h 40m');
ok('top websites text', row[14] === 'YouTube 0h 20m, Gmail 0h 20m');

r = post(p1); r = post(p1);
ok('re-send updates in place (no duplicates)', S('Daily').rows().length === 2);
const apps = S('Apps 2026-12').rows();
ok('apps rows replaced, not duplicated', apps.length - 1 === p1.apps.length + p1.sites.length + p1.windows.length);
ok('hourly rows', S('Hourly 2026-12').rows().length - 1 === p1.hourly.length);
const live = S('Live').rows();
ok('live row with Offline formula', live.length === 2 && live[1][3] === 'active' && /^=IF\(H2="","",IF\(NOW\(\)-H2>TIME\(0,25,0\),"Offline",D2\)\)$/.test(live[1][8]));

const p2 = Object.assign(payload('priya', '=HACK()', 'priya'), { key: 'test-secret-123456' });
post(p2);
daily = S('Daily').rows();
ok('second employee row', daily.length === 3);
ok('formula injection blocked (stored as text, not formula)', daily[2][3] === '=HACK()' && !S('Daily').isFormula(3, 4));
ok('Live status column IS a formula', S('Live').isFormula(2, 9));

// display name mapping
const people = S('Employees');
const prow = people.rows().findIndex((x) => x[1] === 'priya') + 1;
people.getRange(prow, 4).setValue('Priya Sharma');
post(p2);
ok('display name used on next report', S('Daily').rows()[2][2] === 'Priya Sharma');
S('Daily').getRange(3, 3).setValue('old');
ok('refreshNames fixes old rows', refreshNames() === 1 && S('Daily').rows()[2][2] === 'Priya Sharma');

// settings change from sheet
const st = S('Settings'); const srow = st.rows().findIndex((x) => x[0] === 'screenshots') + 1;
st.getRange(srow, 2).setValue(false);
ok('settings change reaches the app', post(p1).settings.screenshots === false);

// screenshot
const img = require('fs').readFileSync(__dirname + '/tiny.jpg').toString('base64');
r = post({ key: 'test-secret-123456', type: 'shot', date: '2026-12-30', time: '10:15', employee: 'Ravi Kumar', computer: 'RAVI-LAPTOP', user: 'ravi', app: 'Excel', title: 'Invoice.xlsx - Excel', activity_pct: 62, image_b64: img });
ok('screenshot accepted', r.ok);
ok('file saved in Drive folder WorkTime Screenshots/2026-12-30/RAVI-LAPTOP - ravi', env.files.length === 1 &&
   env.files[0].folder.name === 'RAVI-LAPTOP - ravi' && env.files[0].folder.parent.name === '2026-12-30' && env.files[0].folder.parent.parent.name === 'WorkTime Screenshots');
const shots = S('Screens 2026-12').rows();
ok('screens row with link', shots.length === 2 && /^=HYPERLINK\("https:\/\/drive.google.com\/file\/d\/\d+\/view","View"\)$/.test(shots[1][7]) && shots[1][6] === 0.62);
ok('no duplicate employee rows', S('Employees').rows().length === 3);

// cleanup: an old folder is trashed, today's kept
env.files[0].folder.parent.parent.createFolder('2020-01-01');
ok('old screenshot folders trashed', cleanupScreenshots() === 1);
console.log(`\n${pass} checks passed`);
