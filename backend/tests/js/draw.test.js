// draw.js: which failed save is told to the user and dropped, and which is kept in the browser to send again.
// node --test backend/tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../../public/assets/draw.js'), 'utf8');
const line = src.slice(src.indexOf('const refused = '), src.indexOf('\n', src.indexOf('const refused = ')));
const refused = new Function(`${line}; return refused;`)();

test('a list the server refused (400: the 300-symbol limit) is not sent again on every visit', () => {
  assert.equal(refused(400), true);
  assert.equal(refused(413), true);
  assert.equal(refused(422), true);
});

test('offline, signed out, rate limited or a server fault: kept here and sent again later', () => {
  for (const s of [0, 401, 403, 408, 429, 500, 502, 503]) assert.equal(refused(s), false, String(s));
});

test('the refused path reads the server\'s own message and does not mark the list dirty', () => {
  const send = src.slice(src.indexOf('function send('), src.indexOf('let flush = '));
  assert.match(send, /refused\(r\.status\)[\s\S]*?\.error[\s\S]*?lsSet\(sym, list, false\)[\s\S]*?return;/);
});
