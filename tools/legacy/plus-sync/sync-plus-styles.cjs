// Archived Electerm Web Plus synchronization tool; never run it. See tools/legacy/README.md.
console.error('Archived tool: the current runtime sources are authoritative.'); process.exit(1)
const fs=require('node:fs'),path=require('node:path')
const root=path.resolve(process.argv[2])
const stylus=require(path.join(root,'node_modules/stylus'))
const compile=file=>stylus(fs.readFileSync(file,'utf8')).render()
fs.writeFileSync('ui/login.css',['ui/web-login.styl','ui/captcha-group.styl'].map(compile).join('\n'))
fs.writeFileSync('settings/native.css',compile('ui/plus-security-settings.styl')+'\n'+compile('ui/captcha-group.styl').trimEnd()+'\n\n'+fs.readFileSync('settings/native-shell.css','utf8'))
