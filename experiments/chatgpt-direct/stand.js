import {createServer} from 'node:http'
import {createHash,randomBytes} from 'node:crypto'
import {readFileSync} from 'node:fs'
import {jwtVerify,createLocalJWKSet} from 'jose'

const issuer='https://auth.openai.com'
const resource='https://api.openai.com/v1'
const random=()=>randomBytes(32).toString('base64url')
const hash=value=>createHash('sha256').update(value).digest('base64url')
const dynamic='dynamic_agent_client'
const callback='/auth/callback'
const page=readFileSync(new URL('./index.html',import.meta.url),'utf8')
const script=readFileSync(new URL('./ui.js',import.meta.url),'utf8')

// Only known protocol values may reach the page. Never echo arbitrary error strings.
const diagnosticHeaders=[
  ['Server',/^(?:cloudflare|nginx|envoy|openresty|istio-envoy|openai|awselb\/2\.0)$/i],
  ['CF-Ray',/^[0-9a-f]{16,32}(?:-[a-z]{3})?$/i],
  ['CF-Mitigated',/^challenge$/i],
  ['x-request-id',/^(?:req_)?(?:[a-f0-9]{16,64}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})$/i]
]
const safeErrors=new Set([
  'invalid_grant','invalid_client','unauthorized_client','invalid_request','unsupported_grant_type',
  'invalid_scope','invalid_target','access_denied','server_error','temporarily_unavailable',
  'invalid_request_error','authentication_error','permission_error','permission_denied','forbidden',
  'oauth_error','rate_limit_error','rate_limit_exceeded','unsupported_country_region_territory'
])
async function exchangeDetails(response){
  const fields=[]
  const type=response.headers.get('content-type')||''
  const media=type.split(';',1)[0].trim().toLowerCase()
  const json=['application/json','application/problem+json'].includes(media)
  if(json||['text/html','text/plain'].includes(media)){
    fields.push('Content-Type: '+(/^[\w+./-]+;\s*charset="?utf-8"?$/i.test(type)?type:media))
  }
  for(const [name,pattern] of diagnosticHeaders){
    const value=response.headers.get(name)
    if(value&&pattern.test(value))fields.push(name+': '+value)
  }
  try{
    if(json){
      const {error}=await response.json()
      for(const key of ['code','type']){
        if(safeErrors.has(error?.[key]))fields.push('error.'+key+': '+error[key])
      }
    }else{
      await response.body?.cancel()
    }
  }catch{
    // Keep only validated headers if the body is malformed or unavailable.
  }
  return fields.length?'\n'+fields.join('\n'):''
}

export function createStand(record,save,remote=fetch){
  let pending, session, tab, busy=false, message=''
  let stage, status
  async function request(label,url,init={}){
    stage=label
    status=''
    const response=await remote(url,{...init,redirect:'error',signal:AbortSignal.timeout(90000)})
    if(!response.ok){
      status=' HTTP '+response.status
      if(url===issuer+'/api/accounts/oauth/token')status+=await exchangeDetails(response)
      throw Error()
    }
    return response
  }
  function begin(origin){
    const attempt={state:random(),nonce:random(),verifier:random(),redirect:origin+callback,until:Date.now()+300000}
    pending=attempt
    const params=new URLSearchParams({
      client_id:record.client||dynamic,ext_agent_host_id:record.host,
      response_type:'code',redirect_uri:attempt.redirect,resource,
      scope:'openid profile email offline_access resource.invoke chatgpt.tokens.use.direct',
      state:attempt.state,nonce:attempt.nonce,code_challenge_method:'S256',code_challenge:hash(attempt.verifier)
    })
    if(!record.client) params.set('agent_name_hint','Экранный суфлёр')
    return issuer+'/api/accounts/authorize?'+params
  }
  async function complete(params,attempt){
    stage='Авторизация'
    status=''
    if(params.has('error')) throw Error()
    const client=params.get('client_id')??record.client
    const code=params.get('code')
    if(!client||client===dynamic||!code||(record.client&&client!==record.client)) throw Error()
    record.client=client
    save(record)
    const body=new URLSearchParams({grant_type:'authorization_code',code,client_id:client,
      redirect_uri:attempt.redirect,code_verifier:attempt.verifier,resource})
    const tokens=await (await request('Обмен кода',issuer+'/api/accounts/oauth/token',{method:'POST',body})).json()
    const received=Date.now()
    const keys=await (await request('JWKS',issuer+'/.well-known/jwks.json')).json()
    stage='Проверка ID token'
    const {payload}=await jwtVerify(tokens.id_token,createLocalJWKSet(keys),{
      issuer,audience:client,algorithms:['RS256'],requiredClaims:['sub','iat','exp','nonce']
    })
    if(payload.nonce!==attempt.nonce||typeof payload.sub!=='string'||!payload.sub||
       payload.iat>received/1000+5||(payload.azp!==undefined&&payload.azp!==client)||
       (Array.isArray(payload.aud)&&payload.aud.length>1&&payload.azp!==client)||
       (record.subject&&record.subject!==hash(payload.sub))) throw Error()
    record.subject=hash(payload.sub)
    save(record)
    stage='Не подтверждено разрешение на использование плана'
    const scopes=typeof tokens.scope==='string'?tokens.scope.split(' '):[]
    if(!scopes.includes('chatgpt.tokens.use.direct')||!scopes.includes('resource.invoke')) throw Error()
    stage='Проверка доступа'
    if(typeof tokens.access_token!=='string'||!tokens.access_token||
       tokens.token_type?.toLowerCase()!=='bearer'||!Number.isFinite(tokens.expires_in)||tokens.expires_in<=0) throw Error()
    session={token:tokens.access_token,until:received+tokens.expires_in*1000,models:[]}
    message='Подпись и разрешение на использование плана проверены.'
  }
  async function generate(res,headers,model,question){
    const start=performance.now()
    const response=await request('Генерация',resource+'/responses',{
      method:'POST',headers:{...headers,'Content-Type':'application/json',Accept:'text/event-stream'},
      body:JSON.stringify({model,stream:true,store:false,instructions:'Ответь кратко по-русски.',input:[{role:'user',content:question}]})
    })
    if(!response.headers.get('content-type')?.startsWith('text/event-stream'))throw Error()
    res.writeHead(200,{'Content-Type':'application/x-ndjson; charset=utf-8'})
    let buffer='',first
    for await(const chunk of response.body.pipeThrough(new TextDecoderStream())){
      buffer+=chunk
      const events=buffer.split(/\r?\n\r?\n/)
      buffer=events.pop()
      for(const event of events){
        const data=event.split(/\r?\n/).filter(x=>x.startsWith('data:')).map(x=>x.slice(5)).join('\n').trim()
        if(!data||data==='[DONE]')continue
        const part=JSON.parse(data)
        if(part.type==='response.output_text.delta'&&typeof part.delta==='string'){
          if(part.delta.trim()) first??=Math.round(performance.now()-start)
          res.write(JSON.stringify({delta:part.delta})+'\n')
        }else if(part.type==='response.completed'&&first!==undefined){
          return res.end(JSON.stringify({done:true,first})+'\n')
        }else if(['response.failed','response.incomplete','error'].includes(part.type))throw Error()
      }
    }
    throw Error()
  }
  const server=createServer(async(req,res)=>{
    const origin='http://127.0.0.1:'+server.address().port
    res.setHeader('Cache-Control','no-store')
    res.setHeader('Referrer-Policy','no-referrer')
    res.setHeader('X-Content-Type-Options','nosniff')
    res.setHeader('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
    function send(code,data){
      res.writeHead(code,{'Content-Type':'application/json; charset=utf-8'})
      res.end(JSON.stringify(data))
    }
    const reject=()=>send(403,{error:'Действие недоступно. Проверьте вход и подтверждение Plus.'})
    if('http://'+req.headers.host!==origin||!req.url.startsWith('/'))return reject()
    if(req.method==='GET'){
      if(req.url==='/'||req.url==='/ui.js'){
        const html=req.url==='/'
        res.writeHead(200,{'Content-Type':(html?'text/html':'text/javascript')+'; charset=utf-8'})
        return res.end(html?page:script)
      }
      if(!req.url.startsWith(callback+'?'))return send(404,{})
      const params=new URLSearchParams(req.url.slice(callback.length+1))
      if(busy||!pending||pending.until<Date.now()||params.get('state')!==pending.state||
        ['state','code','client_id','error'].some(k=>params.getAll(k).length>1))return send(400,{error:'Ссылка недействительна или устарела.'})
      const attempt=pending
      pending=null
      busy=true
      try{await complete(params,attempt)}
      catch{message=stage+status+'\nВход остановлен.'}
      finally{busy=false}
      return res.writeHead(303,{Location:'/'}).end()
    }
    const key=req.headers['x-tab']
    if(req.method!=='POST'||req.headers.origin!==origin||!/^[a-f0-9]{32}$/.test(key||''))return reject()
    let data
    try{
      let raw=''
      req.setEncoding('utf8')
      for await(const chunk of req){raw+=chunk;if(raw.length>8192)throw Error()}
      data=JSON.parse(raw)
      if(!data||typeof data!=='object')throw Error()
    }catch{return send(400,{})}
    if(session&&session.until<=Date.now()){session=null;message='Срок действия истёк.'}
    if(req.url==='/status')return send(200,{ready:!!session&&tab===key,message:tab===key?message:''})
    if(busy)return reject()
    if(req.url==='/login'){
      if(session||pending?.until>Date.now())return reject()
      tab=key
      message=''
      return send(200,{url:begin(origin)})
    }
    if(tab!==key)return reject()
    if(req.url==='/stop'){
      session=pending=null
      send(200,{})
      return server.close()
    }
    if(!session||data.plus!==true)return reject()
    const headers={Authorization:'Bearer '+session.token}
    busy=true
    try{
      if(req.url==='/models'){
        const result=await (await request('Список моделей',resource+'/models',{headers})).json()
        session.models=result.models.filter(m=>m.visibility==='list'&&typeof m.slug==='string'&&m.slug).map(m=>m.slug)
        if(!session.models.length)throw Error()
        const names=Object.fromEntries(result.models.filter(m=>session.models.includes(m.slug)&&
          typeof m.display_name==='string').map(m=>[m.slug,m.display_name]))
        return send(200,{models:session.models,names})
      }
      if(req.url!=='/ask'||!session.models.includes(data.model)||typeof data.question!=='string'||
         !data.question.trim()||data.question.length>1000)return reject()
      session=null
      message='Попытка использована. Сеанс завершён.'
      await generate(res,headers,data.model,data.question)
    }catch{
      session=null
      message=stage+status+'. Операция остановлена. Повтора не будет.'
      if(res.headersSent)res.end(JSON.stringify({error:message})+'\n')
      else send(502,{error:message})
    }finally{busy=false}
  })
  return server
}
