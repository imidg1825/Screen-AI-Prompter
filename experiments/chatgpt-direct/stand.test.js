import test from 'node:test'
import assert from 'node:assert/strict'
import {generateKeyPair,exportJWK,SignJWT} from 'jose'
import {createHash} from 'node:crypto'
import {createStand} from './stand.js'
import {Readable} from 'node:stream'

const keys=await generateKeyPair('RS256')
const jwk=await exportJWK(keys.publicKey)
async function setup(t,options={}){
  const calls=[]
  let nonce, exchange
  const server=createStand({host:'urn:uuid:'+crypto.randomUUID()},()=>{},async(url,init)=>{
    calls.push(url)
    if(options.failure)return options.failure
    if(options.denied) return new Response('private',{status:403})
    if(url.endsWith('/oauth/token')){
      exchange=init.body
      const id=await new SignJWT({nonce,sub:'one',iss:'https://auth.openai.com',aud:'client',...options.claims})
        .setProtectedHeader({alg:'RS256'}).setIssuedAt().setExpirationTime(options.exp||'5m')
        .sign(keys.privateKey)
      return Response.json({access_token:'secret',token_type:'Bearer',expires_in:3600,id_token:id,
        scope:options.scope??'resource.invoke chatgpt.tokens.use.direct'})
    }
    if(url.endsWith('/jwks.json'))return Response.json({keys:[options.badKey?await exportJWK((await generateKeyPair('RS256')).publicKey):jwk]})
    if(url.endsWith('/models'))return Response.json({models:[{slug:'model',visibility:'list'}]})
    if(url.endsWith('/responses'))return new Response('data: {"type":"response.output_text.delta","delta":"Привет"}\n\n'+
      (options.cut?'':'data: {"type":"response.completed"}\n\n'),{headers:{'content-type':'text/event-stream'}})
    throw Error()
  })
  // Dispatch to the real handler without opening a socket.
  server.address=()=>({port:8771})
  const origin='http://127.0.0.1:8771'
  async function fetch(url,init={}){
    const target=new URL(url)
    assert.equal(target.origin,origin)
    const req=Object.assign(Readable.from([init.body||'']),{
      method:init.method||'GET',url:target.pathname+target.search,headers:{host:target.host,...init.headers}
    })
    let status=200,body=''
    const res={
      setHeader(){},
      writeHead(code){status=code;this.headersSent=true;return this},
      write(chunk){body+=chunk},
      end(chunk=''){body+=chunk}
    }
    await server.listeners('request')[0](req,res)
    return new Response(body,{status})
  }
  const post=(path,data={},from=origin)=>fetch(origin+path,{method:'POST',headers:{origin:from,'x-tab':'a'.repeat(32)},body:JSON.stringify(data)})
  assert.equal((await post('/login',{},'https://example.org')).status,403)
  const auth=new URL((await (await post('/login')).json()).url).searchParams
  nonce=auth.get('nonce')
  assert.ok(nonce && auth.get('state'))
  assert.equal(auth.get('client_id'),'dynamic_agent_client')
  assert.equal(calls.length,0)
  const cb=state=>fetch(origin+'/auth/callback?'+new URLSearchParams({state,client_id:'client',code:'abc'}),{redirect:'manual'})
  assert.equal((await cb('wrong')).status,400)
  assert.equal(calls.length,0)
  await cb(auth.get('state'))
  const count=calls.length
  await cb(auth.get('state'))
  assert.equal(calls.length,count)
  return {calls,post,auth,exchange}
}
async function failureMessage(t,failure){
  const {post,calls}=await setup(t,{failure})
  const result=await (await post('/status')).json()
  assert.equal(result.ready,false)
  assert.equal(calls.length,1)
  assert.doesNotMatch(JSON.stringify(result),/PRIVATE|callback|example\.org|access_token/)
  return result.message
}
test('HTML 403 exposes only diagnostic headers and ignores body',async t=>{
  const message=await failureMessage(t,new Response('<html>PRIVATE</html>',{status:403,headers:{
    'Content-Type':'text/html; charset=UTF-8',Server:'cloudflare','CF-Ray':'1234567890abcdef-FRA',
    'CF-Mitigated':'challenge','x-request-id':'req_0123456789abcdef0123456789abcdef',
    'Set-Cookie':'PRIVATE',Location:'https://example.org/callback?code=PRIVATE'
  }}))
  for(const field of ['HTTP 403','Content-Type: text/html; charset=UTF-8','Server: cloudflare',
    'CF-Ray: 1234567890abcdef-FRA','CF-Mitigated: challenge','x-request-id: req_0123456789abcdef0123456789abcdef'])
    assert.ok(message.includes(field),field)
})
test('JSON OAuth error exposes only approved code and type',async t=>{
  const message=await failureMessage(t,Response.json({error:{code:'invalid_grant',type:'invalid_request_error',
    message:'PRIVATE',param:'PRIVATE'},access_token:'PRIVATE'},{status:400}))
  assert.match(message,/HTTP 400/)
  assert.match(message,/error.code: invalid_grant/)
  assert.match(message,/error.type: invalid_request_error/)
})
test('untrusted diagnostic values and malformed JSON stay private',async t=>{
  for(const body of ['{"error":{"code":"PRIVATE","type":"PRIVATE"}}','PRIVATE']){
    const message=await failureMessage(t,new Response(body,{status:403,headers:{
      'Content-Type':'application/json; extra=PRIVATE',Server:'PRIVATE','CF-Ray':'PRIVATE',
      'CF-Mitigated':'PRIVATE','x-request-id':'PRIVATE'
    }}))
    assert.match(message,/HTTP 403/)
  }
})
test('PKCE binding and one explicit generation',async t=>{
  const {post,auth,exchange,calls}=await setup(t)
  assert.equal(exchange.get('client_id'),'client')
  assert.equal(exchange.get('redirect_uri'),auth.get('redirect_uri'))
  assert.equal(createHash('sha256').update(exchange.get('code_verifier')).digest('base64url'),auth.get('code_challenge'))
  assert.equal((await post('/models')).status,403)
  assert.equal(calls.length,2)
  assert.deepEqual((await (await post('/models',{plus:true})).json()).models,['model'])
  const q={plus:true,model:'model',question:'test'}
  assert.equal((await post('/ask',{...q,plus:false})).status,403)
  const body=await (await post('/ask',q)).text()
  assert.match(body,/Привет/)
  assert.match(body,/done/)
  assert.doesNotMatch(body,/secret/)
  assert.equal((await post('/ask',q)).status,403)
  assert.equal(calls.length,4)
})
for(const options of [{claims:{nonce:'bad'}},{claims:{aud:'bad'}},{claims:{iss:'bad'}},{badKey:true},{exp:'-1m'},{scope:''},{scope:'resource.invoke chatgpt.tokens.use.direct.other'},{denied:true}]){
  test('reject '+JSON.stringify(options),async t=>{
    const {calls,post}=await setup(t,options)
    assert.equal((await post('/models',{plus:true})).status,403)
    assert.ok(!calls.some(x=>x.endsWith('/models')))
    if(options.denied)assert.equal(calls.length,1)
  })
}
test('truncated stream is not success',async t=>{
  const {post}=await setup(t,{cut:true})
  await post('/models',{plus:true})
  const body=await (await post('/ask',{plus:true,model:'model',question:'test'})).text()
  assert.match(body,/error/)
  assert.doesNotMatch(body,/done/)
})
