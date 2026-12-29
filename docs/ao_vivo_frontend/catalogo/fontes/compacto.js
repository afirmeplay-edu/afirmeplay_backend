// Catálogos grandes compartilham os arquivos de imagem. A seleção enviada a cada
// jogo permanece independente e só inclui os recursos usados por suas questões.
const niveisAFP=['Abaixo do Básico','Básico','Adequado','Avançado']
function nomeNivel(n){
 const s=String(n||'').trim()
 if(!s||niveisAFP.includes(s))return s
 return niveisAFP.find(x=>x.localeCompare(s,'pt-BR',{sensitivity:'base'})===0)||(/^abaixo$/i.test(s)?niveisAFP[0]:s)
}
function porNivel(q,n){
 return !n||(n==='@'?niveisAFP.includes(nomeNivel(q.dificuldade)):n==='-'?!q.dificuldade:nomeNivel(q.dificuldade)===n)
}
function nivelLista(xs){
 const ns=new Set(xs.map(q=>nomeNivel(q.dificuldade)))
 return [...niveisAFP.filter(n=>ns.has(n)),...[...ns].filter(n=>n&&!niveisAFP.includes(n)).sort()]
}
function empacotar(qs){
 const figuras=[],mapa=new Map()
 const questoes=qs.map(q=>{
   if(!q.imagens?.length)return q
   const {imagens,...dados}=q
   dados.fig=imagens.map(src=>{
    if(!mapa.has(src)){mapa.set(src,figuras.length);figuras.push(src)}
    return mapa.get(src)
   })
   return dados
 })
 return {versao:4,questoes,figuras}
}
function descompactar(b){
 const qs=Array.isArray(b)?b:b?.questoes
 if(!Array.isArray(qs)||!Array.isArray(b?.figuras))return qs
 if(qs.length>10000||b.figuras.length>60000)throw Error('Divida a importação por ano ou componente.')
 let tamanho=0
 return qs.map(q=>{
   if(!q?.fig)return q
   const {fig,...dados}=q
   if(!Array.isArray(fig)||fig.length>6)throw Error('Verifique a lista de imagens da questão.')
   dados.imagens=fig.map(i=>{
    if(!Number.isInteger(i)||i<0||typeof b.figuras[i]!=='string')throw Error('Figura ausente no pacote.')
    tamanho+=b.figuras[i].length
    if(tamanho>190000000)throw Error('Muitas imagens. Divida por ano ou componente.')
    return b.figuras[i]
   })
   return dados
 })
}
function semRepetirTextos(lista,n){
 if(!n)return []
 const chaves=new Set(),primeiros=[],depois=[]
 for(const q of lista){
   const k=q.texto?.trim()
   if(k&&chaves.has(k))depois.push(q)
   else {primeiros.push(q);if(k)chaves.add(k)}
   if(primeiros.length===n)break
 }
 return primeiros.concat(depois).slice(0,n)
}
