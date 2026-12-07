// Fixed host-only allowlist. Never expose credential values or private paths.
export function deploymentFieldStatus(env){
  const result={}
  for(const key of ['HOST','PORT','BASE_PATH','PUBLIC_ORIGIN','ENABLE_AUTH','DISABLE_LOCAL_TERMINAL','PLUS_LOGIN_IP_SOURCE']){
    result[key]={value:String(env[key]??''),hostOnly:true}
  }
  for(const key of ['SERVER_PASS','SERVER_USER','DB_PATH','CAPTCHA_SETTINGS_DIR','PLUS_TRUSTED_PROXY_IPS','TIANAI_URL','TIANAI_TOKEN']){
    result[key]={configured:typeof env[key]==='string'&&env[key].trim()!=='',hostOnly:true}
  }
  return result
}
