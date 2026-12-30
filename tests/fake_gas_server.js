// Emulates the Google Apps Script web app protocol: POST /exec runs doPost, then 302-redirects to a GET
// that returns the output (this is how script.google.com answers). GET /dump returns the mock sheet.
'use strict';
const http = require('http');
const { makeEnv } = require('./gas_mock');
const env = makeEnv({ noCache: true, secret: process.env.SECRET || 'test-secret-123456' });
env.fn.setup();
if (process.env.SHOT_MINUTES) {
  const st = env.ss.getSheetByName('Settings');
  const r = st.rows().findIndex((x) => x[0] === 'screenshot_minutes') + 1;
  st.getRange(r, 2).setValue(Number(process.env.SHOT_MINUTES));
}
const outputs = {}; let n = 0; let posts = 0;
http.createServer((req, res) => {
  const u = new URL(req.url, 'http://x');
  if (req.method === 'POST' && u.pathname === '/macros/s/TEST/exec') {
    let body = ''; req.on('data', (c) => (body += c));
    req.on('end', () => {
      posts++;
      const out = env.fn.doPost({ postData: { contents: body } }).getContent();
      const id = String(++n); outputs[id] = out;
      res.writeHead(302, { Location: `http://127.0.0.1:${PORT}/macros/echo?id=${id}` }); res.end();
    });
    return;
  }
  if (req.method === 'GET' && u.pathname === '/macros/echo') { res.writeHead(200, { 'content-type': 'application/json' }); return res.end(outputs[u.searchParams.get('id')] || '{}'); }
  if (u.pathname === '/dump') {
    const dump = { posts, files: env.files.map((f) => ({ name: f.name, bytes: f.bytes, folder: f.folder.name })) };
    for (const s of env.ss.getSheets()) dump[s.name] = s.rows();
    res.writeHead(200, { 'content-type': 'application/json' }); return res.end(JSON.stringify(dump));
  }
  res.writeHead(404); res.end();
}).listen(PORT = 8765, '127.0.0.1', () => console.log('fake GAS on 8765'));
var PORT;
