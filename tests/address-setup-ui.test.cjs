const test = require('node:test');
const assert = require('node:assert/strict');
const {inspectAddress} = require('../assets/address-setup.js');
test('LAN devices get an explicit repair suggestion using the published port', () => {
 const r = inspectAddress('http://localhost:3001','http://192.168.1.4:8088',4567);
 assert.match(r.issue,/Localhost/); assert.equal(r.suggestion,'http://192.168.1.4:4567');
});
test('LAN and deliberate custom-port URLs remain valid', () => {
 for(const u of ['http://nas:3000','http://192.168.1.4:3001','http://[fd00::1]:3001','https://watch.example.org'])
 assert.equal(inspectAddress(u,'http://192.168.1.4:8088').issue,'');
});
test('public portal does not invent a TLS streaming port or a LAN address', () => {
 assert.equal(inspectAddress('http://localhost:3001','https://portal.example.org').suggestion,'');
});
test('opening on localhost cannot infer another-device address', () => {
 assert.equal(inspectAddress('http://localhost:3001','http://localhost:8088').suggestion,'');
});
test('IPv6 LAN suggestion is properly bracketed', () => {
 assert.equal(inspectAddress('http://localhost:3001','http://[fd00::1]:8088').suggestion,'http://[fd00::1]:3001');
});
