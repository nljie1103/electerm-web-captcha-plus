import { constants, lstatSync, openSync, closeSync, fstatSync, readFileSync, writeFileSync, linkSync, unlinkSync, existsSync } from 'node:fs'
import { join } from 'node:path'
import { randomUUID } from 'node:crypto'

const states=new Set(['idle','queued','running','succeeded','failed'])
const tagPattern=/^v(?:0|[1-9]\d{0,5})\.(?:0|[1-9]\d{0,5})\.(?:0|[1-9]\d{0,5})$/
const phases=new Set(['checking','backup','download','install','health'])
const errors=new Set(['failed-checking','failed-backup','failed-download','failed-install','failed-health','interrupted'])
const unavailable={available:false,state:'unavailable'}
function privateDirectory(path){
  const stat=lstatSync(path)
  if(!stat.isDirectory() || (stat.mode&0o077)!==0 || (process.getuid && stat.uid!==process.getuid()))throw new Error('private-directory-required')
}
function readPrivate(path){
  const fd=openSync(path,constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK)
  try{
    const stat=fstatSync(fd)
    if(!stat.isFile() || stat.nlink!==1 || (stat.mode&0o077)!==0 || stat.size>4096 || (process.getuid&&stat.uid!==process.getuid()))throw new Error('invalid-status')
    return JSON.parse(readFileSync(fd,'utf8'))
  }finally{closeSync(fd)}
}
export function createUpdateQueue(settingsDir,{now=Date.now}={}){
  const dir=join(settingsDir,'online-update')
  const request=join(dir,'request.json')
  const active=join(dir,'active.json')
  function status(){
    try{
      privateDirectory(settingsDir)
      privateDirectory(dir)
      const raw=readPrivate(join(dir,'status.json'))
      if(!states.has(raw.state)||!Number.isSafeInteger(raw.updatedAt))return unavailable
      const fresh=now()-raw.updatedAt>=-5000&&now()-raw.updatedAt<30000
      const working=existsSync(active)||existsSync(request)
      const state=working?(existsSync(active)?'running':'queued'):raw.state
      return {available:fresh,state,tag:tagPattern.test(raw.tag)?raw.tag:null,phase:phases.has(raw.phase)?raw.phase:null,error:errors.has(raw.error)?raw.error:null}
    }catch{return unavailable}
  }
  function enqueue(tag){
    if(!tagPattern.test(tag))throw new Error('invalid-tag')
    const s=status()
    if(!s.available||['queued','running'].includes(s.state)||existsSync(active)||existsSync(request))throw new Error('agent-unavailable-or-busy')
    const id=randomUUID()
    const temp=join(dir,'.request-'+id)
    try{
      writeFileSync(temp,JSON.stringify({id,tag}),{flag:'wx',mode:0o600})
      linkSync(temp,request)
    }finally{try{unlinkSync(temp)}catch{}}
    return {id,tag,state:'queued'}
  }
  return {status,enqueue}
}
