import {createStand} from './stand.js'
import {mkdirSync,readFileSync,writeFileSync,renameSync,existsSync} from 'node:fs'
import {fileURLToPath} from 'node:url'

const folder=fileURLToPath(new URL('./.local/',import.meta.url))
const file=folder+'registration.json'
function save(record){
  writeFileSync(file+'.tmp',JSON.stringify(record))
  renameSync(file+'.tmp',file)
}
try{
  mkdirSync(folder,{recursive:true})
    const record=existsSync(file)?JSON.parse(readFileSync(file,'utf8')):{host:'urn:uuid:'+crypto.randomUUID()}
    if(!/^urn:uuid:[a-f0-9-]{36}$/.test(record.host))throw Error()
    const server=createStand(record,save)
    server.on('listening',()=>{
      save(record)
      console.log('http://127.0.0.1:8771/')
    })
  server.on('error',()=>{console.error('Не удалось запустить стенд на порту 8771.');process.exitCode=1})
  server.listen(8771,'127.0.0.1')
}catch{console.error('Ошибка инициализации стенда.');process.exitCode=1}
