const el=id=>document.getElementById(id)
const tab=sessionStorage.tab??=crypto.randomUUID().replaceAll('-','')
const show=text=>el('status').textContent=text
async function post(path,data={}){
  const res=await fetch('/'+path,{method:'POST',headers:{'X-Tab':tab},body:JSON.stringify(data)})
  if(!res.ok){
    show((await res.json()).error||'Операция остановлена.')
    return
  }
  return path==='ask'?res.body:res.json()
}
function action(id,fn){
  el(id).onclick=async()=>{
    el(id).disabled=true
    try{await fn()}catch{show('Связь со стендом прервана.')}
  }
}
function controls(){
  el('models').disabled=!el('plus').checked||!el('test').hidden
  el('ask').disabled=!el('plus').checked||!el('question').value.trim()
}
el('plus').checked=false
el('plus').onchange=el('question').oninput=controls
action('login',async()=>{
  const data=await post('login')
  if(data)location.assign(data.url)
})
action('models',async()=>{
  const result=await post('models',{plus:el('plus').checked})
  if(!result)return
  for(const name of result.models)el('model').add(new Option(result.names?.[name]||name,name))
  el('test').hidden=false
  controls()
  show('Выберите модель и проверьте текст перед отправкой.')
})
action('ask',async()=>{
  el('plan').hidden=el('test').hidden=true
  show('Ожидание ответа…')
  const body=await post('ask',{plus:el('plus').checked,model:el('model').value,question:el('question').value})
  if(!body)return
  let buffer=''
  const reader=body.pipeThrough(new TextDecoderStream()).getReader()
  while(true){
    const {value,done}=await reader.read()
    if(done)return show('Поток прерван.')
    const parts=(buffer+value).split('\n')
    buffer=parts.pop()
    for(const line of parts){
      const event=JSON.parse(line)
      if(event.error)return show(event.error)
      if(event.done)return show('Готово. Первый непустой фрагмент за '+event.first+' мс.')
      el('answer').textContent+=event.delta
    }
  }
})
action('stop',async()=>{
  if(await post('stop')){
    el('plan').hidden=el('test').hidden=el('login').hidden=true
    show('Стенд остановлен.')
  }
})
post('status').then(data=>{
  show(data.message||'Войдите и разрешите приложению использовать ваш план ChatGPT.')
  el('login').hidden=data.ready
  el('login').disabled=false
  el('plan').hidden=!data.ready
  el('stop').hidden=!data.message
}).catch(()=>show('Стенд недоступен.'))
