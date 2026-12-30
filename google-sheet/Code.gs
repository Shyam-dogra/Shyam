/**
 * WorkTime: Google Sheet backend v1.0 (Google Apps Script)
 *
 * Setup (once, by the admin, ~10 minutes):
 *  1. Create a new Google Sheet, e.g. "WorkTime".
 *  2. Extensions > Apps Script. Delete the sample code, paste this whole file, Save.
 *  3. Change SECRET below to a long random text (same value goes into the app build as WORKTIME_KEY).
 *  4. Select the function "setup" in the toolbar and click Run. Allow the permissions it asks for.
 *  5. Deploy > New deployment > type "Web app": Execute as "Me", Who has access "Anyone" > Deploy.
 *     Copy the Web app URL (ends with /exec). It goes into the app build as WORKTIME_URL.
 *  6. After changing this code later: Deploy > Manage deployments > Edit > Version "New version" > Deploy
 *     (keeps the same URL).
 *
 * The employee app POSTs JSON: {type:"day", ...daily summary} or {type:"shot", ...screenshot}.
 * Every reply carries the current Settings so the admin can change the app without reinstalling.
 */
const SECRET = 'CHANGE-ME-to-a-long-random-text';

const SHEETS = {
  LIVE: 'Live', DAILY: 'Daily', PEOPLE: 'Employees', SETTINGS: 'Settings', REPORT: 'Report',
};
const DAILY_HEAD = ['Key', 'Date', 'Employee', 'Computer', 'Windows user', 'Start', 'End', 'Active', 'Idle',
  'Breaks', 'PC on', 'Active % of PC on', 'Activity %', 'Top apps', 'Top websites', 'Active periods',
  'Break periods', 'Last update', 'App version'];
const LIVE_HEAD = ['Key', 'Employee', 'Computer', 'Status (reported)', 'Current app', 'Current window',
  'Active today', 'Last update', 'Status now'];
const APPS_HEAD = ['Key', 'Date', 'Employee', 'Computer', 'Type', 'Name', 'Time', '% of active'];
const HOURLY_HEAD = ['Key', 'Date', 'Employee', 'Computer', 'Hour', 'Active', 'Activity %', 'Top app'];
const SHOTS_HEAD = ['Date', 'Time', 'Employee', 'Computer', 'App', 'Window', 'Activity %', 'Screenshot'];
const PEOPLE_HEAD = ['Computer', 'Windows user', 'Detected name', 'Display name (edit this)', 'First seen'];
const SETTINGS_ROWS = [
  ['Setting', 'Value', 'What it does'],
  ['screenshots', true, 'TRUE = take screenshots while the employee is active'],
  ['screenshot_minutes', 15, 'One screenshot in every N minutes, at a random moment'],
  ['blur', false, 'TRUE = blur screenshots (shows activity, hides details)'],
  ['notify_screenshot', true, 'TRUE = employee sees a small notice when a screenshot is taken'],
  ['titles', true, 'TRUE = record window titles and websites. FALSE = app names only'],
  ['idle_minutes', 5, 'No keyboard/mouse for this many minutes = idle / break'],
  ['upload_minutes', 10, 'How often each computer sends its report'],
  ['screenshot_keep_days', 30, 'Screenshots older than this are deleted from Drive automatically'],
];
const SHOT_FOLDER = 'WorkTime Screenshots';

// ------------------------------------------------------------------ web app
function doGet() {
  return json_({ ok: true, app: 'WorkTime', note: 'Send data with POST.' });
}

function doPost(e) {
  let d;
  try {
    d = JSON.parse(e.postData.contents);
  } catch (err) {
    return json_({ ok: false, error: 'Bad JSON' });
  }
  if (!d || typeof d.key !== 'string' || d.key !== SECRET) return json_({ ok: false, error: 'Unauthorized' });
  if (!/^\d{4}-\d{2}-\d{2}$/.test(String(d.date || ''))) return json_({ ok: false, error: 'Bad date' });
  try {
    let fileUrl = null;
    if (d.type === 'shot') fileUrl = saveShotFile_(d); // Drive work outside the lock
    const lock = LockService.getScriptLock();
    if (!lock.tryLock(25000)) return json_({ ok: false, error: 'Busy, try again' });
    try {
      if (d.type === 'day') saveDay_(d);
      else if (d.type === 'shot') saveShotRow_(d, fileUrl);
      else return json_({ ok: false, error: 'Unknown type' });
    } finally {
      lock.releaseLock();
    }
    return json_({ ok: true, settings: settings_() });
  } catch (err) {
    return json_({ ok: false, error: String(err && err.message || err) });
  }
}

function json_(o) {
  return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON);
}

// ------------------------------------------------------------------ helpers
/** Text that cannot turn into a formula when written to a cell. */
function txt_(v, max) {
  let s = String(v == null ? '' : v).slice(0, max || 500);
  if (/^[=+\-@]/.test(s)) s = "'" + s;
  return s;
}
/** 'yyyy-mm-dd' -> spreadsheet date serial (time zone independent). */
function dateSerial_(ymd) {
  const p = ymd.split('-').map(Number);
  return (Date.UTC(p[0], p[1] - 1, p[2]) - Date.UTC(1899, 11, 30)) / 86400000;
}
/** 'HH:MM' -> fraction of a day, '' if empty. */
function clock_(s) {
  const m = /^(\d{1,2}):(\d{2})$/.exec(String(s || ''));
  return m ? (Number(m[1]) * 60 + Number(m[2])) / 1440 : '';
}
/** minutes -> fraction of a day (formatted [h]:mm in the sheet). */
function dur_(min) {
  const n = Number(min);
  return isFinite(n) && n > 0 ? n / 1440 : 0;
}
function pct_(n) {
  return n === null || n === undefined || n === '' || !isFinite(Number(n)) ? '' : Number(n) / 100;
}
function fmtMin_(m) {
  m = Math.round(Number(m) || 0);
  return Math.floor(m / 60) + 'h ' + ('0' + (m % 60)).slice(-2) + 'm';
}
function rowKey_(date, computer, user) {
  return [date, String(computer || '').toLowerCase(), String(user || '').toLowerCase()].join('|');
}
function sheet_(name, head, formats) {
  const ss = SpreadsheetApp.getActive();
  let sh = ss.getSheetByName(name);
  if (!sh) {
    sh = ss.insertSheet(name);
    sh.getRange(1, 1, 1, head.length).setValues([head]).setFontWeight('bold');
    sh.setFrozenRows(1);
    Object.keys(formats || {}).forEach(function (col) {
      sh.getRange(col + ':' + col).setNumberFormat(formats[col]);
    });
    if (head[0] === 'Key') sh.hideColumns(1);
  }
  return sh;
}
const FMT = { date: 'yyyy-mm-dd', time: 'hh:mm', dur: '[h]:mm', pct: '0%', stamp: 'yyyy-mm-dd hh:mm' };
function monthName_(prefix, ymd) {
  return prefix + ' ' + ymd.slice(0, 7);
}
/** Row numbers (sorted, descending) whose column A equals key. */
function findKeyRows_(sh, key) {
  if (sh.getLastRow() < 2) return [];
  return sh.getRange(2, 1, sh.getLastRow() - 1, 1).createTextFinder(key).matchEntireCell(true).matchCase(true)
    .findAll().map(function (r) { return r.getRow(); }).sort(function (a, b) { return b - a; });
}
/** Delete all rows with this key (from the bottom, in contiguous blocks), then append new rows. */
function replaceRows_(sh, key, rows) {
  const found = findKeyRows_(sh, key);
  let i = 0;
  while (i < found.length) {
    let j = i;
    while (j + 1 < found.length && found[j + 1] === found[j] - 1) j++;
    sh.deleteRows(found[j], j - i + 1);
    i = j + 1;
  }
  if (rows.length) sh.getRange(sh.getLastRow() + 1, 1, rows.length, rows[0].length).setValues(rows);
}
/** Update the row with this key in place, or append it. */
function upsertRow_(sh, key, row) {
  const found = findKeyRows_(sh, key);
  if (found.length) sh.getRange(found[found.length - 1], 1, 1, row.length).setValues([row]);
  else sh.getRange(sh.getLastRow() + 1, 1, 1, row.length).setValues([row]);
}

// ------------------------------------------------------------------ employees + settings
function employeeName_(computer, user, detected) {
  const sh = sheet_(SHEETS.PEOPLE, PEOPLE_HEAD, { E: FMT.stamp });
  const n = sh.getLastRow();
  const vals = n > 1 ? sh.getRange(2, 1, n - 1, 4).getValues() : [];
  const c = String(computer).toLowerCase(), u = String(user).toLowerCase();
  for (let i = 0; i < vals.length; i++) {
    if (String(vals[i][0]).toLowerCase() === c && String(vals[i][1]).toLowerCase() === u) {
      return String(vals[i][3] || vals[i][2] || user);
    }
  }
  sh.getRange(n + 1, 1, 1, 5).setValues([[txt_(computer, 100), txt_(user, 100), txt_(detected, 100), '', new Date()]]);
  return String(detected || user);
}

function settings_() {
  const cache = CacheService.getScriptCache();
  const hit = cache.get('settings');
  if (hit) return JSON.parse(hit);
  const out = {};
  SETTINGS_ROWS.slice(1).forEach(function (r) { out[r[0]] = r[1]; });
  const sh = SpreadsheetApp.getActive().getSheetByName(SHEETS.SETTINGS);
  if (sh && sh.getLastRow() > 1) {
    sh.getRange(2, 1, sh.getLastRow() - 1, 2).getValues().forEach(function (r) {
      const k = String(r[0]).trim();
      if (k && Object.prototype.hasOwnProperty.call(out, k) && r[1] !== '') out[k] = r[1];
    });
  }
  cache.put('settings', JSON.stringify(out), 60);
  return out;
}

// ------------------------------------------------------------------ daily report
function list_(arr, n) {
  return (arr || []).slice(0, n).map(function (x) { return x[0] + ' ' + fmtMin_(x[1]); }).join(', ');
}

function saveDay_(d) {
  const name = employeeName_(d.computer, d.user, d.employee);
  const key = rowKey_(d.date, d.computer, d.user);
  const date = dateSerial_(d.date);
  const onMin = Number(d.on_min) || 0, activeMin = Number(d.active_min) || 0;
  const breaks = d.breaks || [];

  // Daily: one row per employee per day
  const daily = sheet_(SHEETS.DAILY, DAILY_HEAD, {
    B: FMT.date, F: FMT.time, G: FMT.time, H: FMT.dur, I: FMT.dur, J: FMT.dur, K: FMT.dur,
    L: FMT.pct, M: FMT.pct, R: FMT.stamp,
  });
  upsertRow_(daily, key, [
    key, date, txt_(name, 100), txt_(d.computer, 100), txt_(d.user, 100), clock_(d.start), clock_(d.end),
    dur_(activeMin), dur_(d.idle_min), dur_(d.break_min), dur_(onMin), onMin ? activeMin / onMin : '',
    pct_(d.activity_pct), txt_(list_(d.apps, 5), 1000), txt_(list_(d.sites, 5), 1000),
    txt_(d.periods, 20000), txt_(breaks.map(function (b) { return b[0] + '-' + b[1] + ' (' + fmtMin_(b[2]) + ')'; }).join(', '), 20000),
    new Date(), txt_(d.version, 20),
  ]);

  // Apps / websites / windows: one row each, in a sheet per month
  const apps = sheet_(monthName_('Apps', d.date), APPS_HEAD, { B: FMT.date, G: FMT.dur, H: FMT.pct });
  const rows = [];
  [['App', d.apps], ['Website', d.sites], ['Window', d.windows]].forEach(function (pair) {
    (pair[1] || []).forEach(function (x) {
      rows.push([key, date, txt_(name, 100), txt_(d.computer, 100), pair[0], txt_(x[0], 300), dur_(x[1]),
        activeMin ? Number(x[1]) / activeMin : '']);
    });
  });
  replaceRows_(apps, key, rows);

  // Hourly
  const hourly = sheet_(monthName_('Hourly', d.date), HOURLY_HEAD, { B: FMT.date, F: FMT.dur, G: FMT.pct });
  replaceRows_(hourly, key, (d.hourly || []).map(function (h) {
    return [key, date, txt_(name, 100), txt_(d.computer, 100), ('0' + h[0]).slice(-2) + ':00', dur_(h[1]),
      pct_(h[2]), txt_(h[3], 100)];
  }));

  // Live status (only for today's reports)
  if (d.now) {
    const live = sheet_(SHEETS.LIVE, LIVE_HEAD, { G: FMT.dur, H: FMT.stamp });
    const lkey = rowKey_('', d.computer, d.user);
    const found = findKeyRows_(live, lkey);
    const r = found.length ? found[found.length - 1] : live.getLastRow() + 1;
    const mins = Math.max(15, 2 * (Number(settings_().upload_minutes) || 10) + 5);
    live.getRange(r, 1, 1, 9).setValues([[
      lkey, txt_(name, 100), txt_(d.computer, 100), txt_(d.now.status, 20), txt_(d.now.app, 100),
      txt_(d.now.title, 300), dur_(activeMin), new Date(),
      '=IF(H' + r + '="","",IF(NOW()-H' + r + '>TIME(0,' + mins + ',0),"Offline",D' + r + '))',
    ]]);
  }
}

// ------------------------------------------------------------------ screenshots
function shotRoot_() {
  const props = PropertiesService.getScriptProperties();
  const id = props.getProperty('SHOT_ROOT');
  if (id) {
    try { return DriveApp.getFolderById(id); } catch (e) { /* deleted: recreate */ }
  }
  const f = DriveApp.createFolder(SHOT_FOLDER);
  props.setProperty('SHOT_ROOT', f.getId());
  return f;
}

function childFolder_(parent, name) {
  const it = parent.getFoldersByName(name);
  return it.hasNext() ? it.next() : parent.createFolder(name);
}

function saveShotFile_(d) {
  if (!d.image_b64 || String(d.image_b64).length > 8000000) throw new Error('Bad screenshot');
  // Runs outside the lock: no sheet writes here. Folder = computer + Windows user (stable, unique).
  const day = childFolder_(shotRoot_(), d.date);
  const who = (String(d.computer || '') + ' - ' + String(d.user || '')).replace(/[\\/:*?"<>|]/g, '_').slice(0, 80);
  const folder = childFolder_(day, who);
  const blob = Utilities.newBlob(Utilities.base64Decode(d.image_b64), 'image/jpeg',
    d.date + ' ' + String(d.time || '').replace(':', '-') + ' ' + String(d.computer || '') + '.jpg');
  return folder.createFile(blob).getUrl();
}

function saveShotRow_(d, url) {
  const name = employeeName_(d.computer, d.user, d.employee);
  const sh = sheet_(monthName_('Screens', d.date), SHOTS_HEAD, { A: FMT.date, B: FMT.time, G: FMT.pct });
  const r = sh.getLastRow() + 1;
  sh.getRange(r, 1, 1, 8).setValues([[
    dateSerial_(d.date), clock_(d.time), txt_(name, 100), txt_(d.computer, 100), txt_(d.app, 100),
    txt_(d.title, 300), pct_(d.activity_pct), '=HYPERLINK("' + String(url).replace(/"/g, '') + '","View")',
  ]]);
}

/** Daily trigger: trash screenshot day-folders older than screenshot_keep_days. */
function cleanupScreenshots() {
  const keep = Number(settings_().screenshot_keep_days) || 30;
  const cutoff = Utilities.formatDate(new Date(Date.now() - keep * 86400000),
    SpreadsheetApp.getActive().getSpreadsheetTimeZone(), 'yyyy-MM-dd');
  const it = shotRoot_().getFolders();
  let n = 0;
  while (it.hasNext()) {
    const f = it.next();
    if (/^\d{4}-\d{2}-\d{2}$/.test(f.getName()) && f.getName() < cutoff) {
      f.setTrashed(true);
      n++;
    }
  }
  return n;
}

// ------------------------------------------------------------------ setup + menu
function setup() {
  const ss = SpreadsheetApp.getActive();
  sheet_(SHEETS.LIVE, LIVE_HEAD, { G: FMT.dur, H: FMT.stamp });
  sheet_(SHEETS.DAILY, DAILY_HEAD, {
    B: FMT.date, F: FMT.time, G: FMT.time, H: FMT.dur, I: FMT.dur, J: FMT.dur, K: FMT.dur,
    L: FMT.pct, M: FMT.pct, R: FMT.stamp,
  });
  sheet_(SHEETS.PEOPLE, PEOPLE_HEAD, { E: FMT.stamp });
  if (!ss.getSheetByName(SHEETS.SETTINGS)) {
    const st = ss.insertSheet(SHEETS.SETTINGS);
    st.getRange(1, 1, SETTINGS_ROWS.length, 3).setValues(SETTINGS_ROWS);
    st.getRange(1, 1, 1, 3).setFontWeight('bold');
    st.setFrozenRows(1);
  }
  if (!ss.getSheetByName(SHEETS.REPORT)) buildReport_(ss.insertSheet(SHEETS.REPORT));
  const blank = ss.getSheetByName('Sheet1');
  if (blank && blank.getLastRow() === 0 && ss.getSheets().length > 1) ss.deleteSheet(blank);
  ss.setRecalculationInterval(SpreadsheetApp.RecalculationInterval.ON_CHANGE_AND_MINUTE);
  shotRoot_();
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'cleanupScreenshots') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('cleanupScreenshots').timeBased().everyDays(1).atHour(2).create();
  return 'WorkTime sheet is ready. Now deploy it as a Web app (see the top of the code).';
}

function buildReport_(sh) {
  sh.getRange('A1:B2').setValues([['From', '=TODAY()-6'], ['To', '=TODAY()']]);
  sh.getRange('B1:B2').setNumberFormat(FMT.date);
  sh.getRange('A1:A2').setFontWeight('bold');
  sh.getRange('D1').setValue('Change From/To dates. Apps and websites use the month of the To date.');
  const from = '"&TEXT($B$1,"yyyy-mm-dd")&"', to = '"&TEXT($B$2,"yyyy-mm-dd")&"';
  sh.getRange('A4').setValue('Working time per employee').setFontWeight('bold');
  sh.getRange('A5').setFormula('=IFERROR(QUERY(Daily!B2:M,"select C, count(B), sum(H), sum(I), sum(J), sum(K), avg(M) ' +
    'where B >= date \'' + from + '\' and B <= date \'' + to + '\' group by C order by sum(H) desc ' +
    'label C \'Employee\', count(B) \'Days\', sum(H) \'Active\', sum(I) \'Idle\', sum(J) \'Breaks\', ' +
    'sum(K) \'PC on\', avg(M) \'Avg activity %\'",0),"No data for these dates")');
  sh.getRange('C6:F200').setNumberFormat(FMT.dur);
  sh.getRange('G6:G200').setNumberFormat(FMT.pct);
  const month = '"\'Apps "&TEXT($B$2,"yyyy-mm")&"\'!B2:H"';
  sh.getRange('I4').setValue('Apps').setFontWeight('bold');
  sh.getRange('I5').setFormula('=IFERROR(QUERY(INDIRECT(' + month + '),"select C, F, sum(G) where E = \'App\' and ' +
    'B >= date \'' + from + '\' and B <= date \'' + to + '\' group by C, F order by C, sum(G) desc ' +
    'label C \'Employee\', F \'App\', sum(G) \'Time\'",0),"No data")');
  sh.getRange('K6:K500').setNumberFormat(FMT.dur);
  sh.getRange('M4').setValue('Websites').setFontWeight('bold');
  sh.getRange('M5').setFormula('=IFERROR(QUERY(INDIRECT(' + month + '),"select C, F, sum(G) where E = \'Website\' and ' +
    'B >= date \'' + from + '\' and B <= date \'' + to + '\' group by C, F order by C, sum(G) desc ' +
    'label C \'Employee\', F \'Website\', sum(G) \'Time\'",0),"No data")');
  sh.getRange('O6:O500').setNumberFormat(FMT.dur);
}

/** Apply names typed in Employees > "Display name" to all Daily rows. */
function refreshNames() {
  const ss = SpreadsheetApp.getActive();
  const people = ss.getSheetByName(SHEETS.PEOPLE), daily = ss.getSheetByName(SHEETS.DAILY);
  if (!people || !daily || daily.getLastRow() < 2) return 0;
  const map = {};
  people.getRange(2, 1, Math.max(1, people.getLastRow() - 1), 4).getValues().forEach(function (r) {
    if (r[3]) map[String(r[0]).toLowerCase() + '|' + String(r[1]).toLowerCase()] = String(r[3]);
  });
  const rng = daily.getRange(2, 1, daily.getLastRow() - 1, 5);
  const vals = rng.getValues();
  let n = 0;
  vals.forEach(function (r) {
    const nm = map[String(r[3]).toLowerCase() + '|' + String(r[4]).toLowerCase()];
    if (nm && r[2] !== nm) { r[2] = nm; n++; }
  });
  if (n) daily.getRange(2, 3, vals.length, 1).setValues(vals.map(function (r) { return [r[2]]; }));
  return n;
}

function onOpen() {
  SpreadsheetApp.getUi().createMenu('WorkTime')
    .addItem('Set up / repair sheets', 'setup')
    .addItem('Apply display names to Daily', 'refreshNames')
    .addItem('Delete old screenshots now', 'cleanupScreenshots')
    .addToUi();
}
