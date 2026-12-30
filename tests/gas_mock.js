// Minimal in-memory mock of the Google Apps Script services used by google-sheet/Code.gs.
// Lets us run Code.gs in Node to test its logic. It is NOT Google: formulas are stored, not evaluated.
'use strict';
const fs = require('fs');
const vm = require('vm');

function colNum(letters) { return letters.toUpperCase().split('').reduce((n, ch) => n * 26 + ch.charCodeAt(0) - 64, 0); }

class Range {
  constructor(sheet, row, col, nr, nc) { Object.assign(this, { sheet, row, col, nr, nc }); }
  getRow() { return this.row; }
  getColumn() { return this.col; }
  getValues() {
    const out = [];
    for (let r = 0; r < this.nr; r++) {
      const line = [];
      for (let c = 0; c < this.nc; c++) { const v = (this.sheet.cells[this.row - 1 + r] || [])[this.col - 1 + c]; line.push(v === undefined ? '' : v); }
      out.push(line);
    }
    return out;
  }
  setValues(vals) {
    if (vals.length !== this.nr || vals.some((r) => r.length !== this.nc)) throw new Error(`setValues size mismatch: range ${this.nr}x${this.nc}, data ${vals.length}x${vals[0] && vals[0].length}`);
    vals.forEach((line, r) => line.forEach((v, c) => {
      const rr = this.row - 1 + r, cc = this.col - 1 + c;
      this.sheet.cells[rr] = this.sheet.cells[rr] || [];
      const k = rr + ',' + cc;
      // Like Sheets: a leading apostrophe forces plain text and is not part of the value
      if (typeof v === 'string' && v.startsWith("'")) { v = v.slice(1); this.sheet.textCells.add(k); }
      else this.sheet.textCells.delete(k);
      this.sheet.cells[rr][cc] = v;
    }));
    return this;
  }
  setValue(v) { return this.setValues([[v]]); }
  setFormula(f) { return this.setValues([[f]]); }
  setNumberFormat(f) { this.sheet.formats.push([this.row, this.col, f]); return this; }
  setFontWeight() { return this; }
  createTextFinder(text) {
    const range = this; let entire = false, mcase = false;
    const f = {
      matchEntireCell(b) { entire = b; return f; },
      matchCase(b) { mcase = b; return f; },
      findAll() {
        const hits = [];
        range.getValues().forEach((line, r) => line.forEach((v, c) => {
          let a = String(v), b = String(text);
          if (!mcase) { a = a.toLowerCase(); b = b.toLowerCase(); }
          if (entire ? a === b : a.includes(b)) hits.push(new Range(range.sheet, range.row + r, range.col + c, 1, 1));
        }));
        return hits;
      },
    };
    return f;
  }
}

class Sheet {
  constructor(name) { this.name = name; this.cells = []; this.formats = []; this.frozen = 0; this.hidden = []; this.textCells = new Set(); }
  isFormula(row, col) { const v = (this.cells[row - 1] || [])[col - 1]; return typeof v === 'string' && v.startsWith('=') && !this.textCells.has((row - 1) + ',' + (col - 1)); }
  getName() { return this.name; }
  getLastRow() { for (let i = this.cells.length - 1; i >= 0; i--) if ((this.cells[i] || []).some((v) => v !== undefined && v !== '')) return i + 1; return 0; }
  getRange(a, b, c, d) {
    if (typeof a === 'number') { if (a < 1 || b < 1) throw new Error('bad range'); return new Range(this, a, b, c || 1, d || 1); }
    let m = /^([A-Z]+):([A-Z]+)$/.exec(a);
    if (m) return new Range(this, 1, colNum(m[1]), 1000, colNum(m[2]) - colNum(m[1]) + 1);
    m = /^([A-Z]+)(\d+)(?::([A-Z]+)(\d+))?$/.exec(a);
    if (!m) throw new Error('bad A1 ' + a);
    const r1 = +m[2], c1 = colNum(m[1]), r2 = m[4] ? +m[4] : r1, c2 = m[3] ? colNum(m[3]) : c1;
    return new Range(this, r1, c1, r2 - r1 + 1, c2 - c1 + 1);
  }
  appendRow(v) { this.cells[this.getLastRow()] = v.slice(); return this; }
  deleteRows(pos, n) {
    this.cells.splice(pos - 1, n);
    const moved = new Set();
    for (const k of this.textCells) { const [r, c] = k.split(',').map(Number); if (r < pos - 1) moved.add(k); else if (r >= pos - 1 + n) moved.add((r - n) + ',' + c); }
    this.textCells = moved;
  }
  setFrozenRows(n) { this.frozen = n; }
  hideColumns(c) { this.hidden.push(c); }
  rows() { return this.cells.slice(0, this.getLastRow()).map((r) => (r || []).slice()); }
}

function makeEnv(opts = {}) {
  const sheets = [new Sheet('Sheet1')];
  const ss = {
    getSheetByName: (n) => sheets.find((s) => s.name === n) || null,
    insertSheet: (n) => { if (sheets.some((s) => s.name === n)) throw new Error('exists ' + n); const s = new Sheet(n); sheets.push(s); return s; },
    getSheets: () => sheets.slice(),
    deleteSheet: (s) => sheets.splice(sheets.indexOf(s), 1),
    getSpreadsheetTimeZone: () => 'Asia/Kolkata',
    setRecalculationInterval: (v) => { ss.recalc = v; },
  };
  let nextId = 1;
  const files = [];
  function folder(name, parent) {
    const f = {
      id: 'f' + nextId++, name, parent, children: [], trashed: false,
      getId: () => f.id, getName: () => f.name,
      createFolder: (n) => { const c = folder(n, f); f.children.push(c); return c; },
      getFoldersByName: (n) => iter(f.children.filter((c) => c.name === n && !c.trashed)),
      getFolders: () => iter(f.children.filter((c) => !c.trashed)),
      createFile: (blob) => { const file = { name: blob.name, bytes: blob.bytes.length, folder: f, getUrl: () => 'https://drive.google.com/file/d/' + nextId++ + '/view' }; files.push(file); return file; },
      setTrashed: (b) => { f.trashed = b; },
    };
    folders[f.id] = f;
    return f;
  }
  const folders = {};
  const rootDrive = folder('My Drive', null);
  function iter(arr) { let i = 0; return { hasNext: () => i < arr.length, next: () => arr[i++] }; }
  const props = {}, cache = {}, triggers = [];
  const ctx = {
    console,
    SpreadsheetApp: { getActive: () => ss, RecalculationInterval: { ON_CHANGE_AND_MINUTE: 'ON_CHANGE_AND_MINUTE' }, getUi: () => { throw new Error('no UI in test'); } },
    DriveApp: {
      getFolderById: (id) => { if (!folders[id] || folders[id].trashed) throw new Error('not found'); return folders[id]; },
      createFolder: (n) => rootDrive.createFolder(n),
    },
    Utilities: {
      newBlob: (bytes, type, name) => ({ bytes, type, name }),
      base64Decode: (s) => Array.from(Buffer.from(s, 'base64')),
      formatDate: (d) => d.toISOString().slice(0, 10),
    },
    ContentService: { MimeType: { JSON: 'json' }, createTextOutput: (s) => ({ content: s, setMimeType() { return this; }, getContent() { return s; } }) },
    LockService: { getScriptLock: () => ({ tryLock: () => true, releaseLock: () => {} }) },
    CacheService: { getScriptCache: () => ({ get: (k) => (opts.noCache ? null : cache[k] || null), put: (k, v) => { cache[k] = v; } }) },
    PropertiesService: { getScriptProperties: () => ({ getProperty: (k) => props[k] || null, setProperty: (k, v) => { props[k] = v; } }) },
    ScriptApp: {
      getProjectTriggers: () => triggers.slice(),
      deleteTrigger: (t) => triggers.splice(triggers.indexOf(t), 1),
      newTrigger: (fn) => { const b = { timeBased: () => b, everyDays: () => b, atHour: () => b, create: () => { const t = { getHandlerFunction: () => fn }; triggers.push(t); return t; } }; return b; },
    },
    Date, JSON, Math, Number, String, Object, Array, RegExp, isFinite, Error,
  };
  vm.createContext(ctx);
  const code = fs.readFileSync(opts.codePath || __dirname + '/../google-sheet/Code.gs', 'utf8').replace(/const SECRET = '[^']*'/, "const SECRET = '" + (opts.secret || 'test-secret-123456') + "'");
  vm.runInContext(code + '\n;this.__exports = { doPost, doGet, setup, refreshNames, cleanupScreenshots };', ctx);
  return { ctx, ss, files, rootDrive, triggers, cache, fn: ctx.__exports };
}

module.exports = { makeEnv };
