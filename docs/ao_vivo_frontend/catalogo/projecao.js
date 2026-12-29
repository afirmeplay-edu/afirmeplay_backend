let m
const stats=(ma,i)=>({pts:ma.logs[i]?.pts||0})
const extra=`
:host{display:block;min-width:0;max-width:100%;font-family:Nunito,Arial,sans-serif}
.playing .challenge{border:0;box-shadow:none;padding:5px 0 0;background:transparent}
.stagehead h2{font-size:clamp(20px,2vw,27px);color:var(--theme);line-height:1.17}
.stagehead p{font-size:16px;line-height:1.35;max-width:680px;margin:5px auto}
.playing .challenge>.row:empty{display:none}
.vc-nome strong{display:block;max-width:90px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.playing .challenge .choices{margin:12px auto}
.playing .challenge .animals{grid-template-columns:repeat(3,minmax(0,1fr))}
.choice{min-width:0}
.dp-palco{container-type:normal}
:host([bloqueada]){pointer-events:none}
@media(min-width:720px) and (max-height:850px){
 .playing .challenge .animals .jumbo{height:93px;min-height:0}
 .playing .challenge .choices{padding:13px}
 .par-roleta{max-height:385px}
}
@media(max-width:760px){
 .vc-nome strong{display:none}
 .playing .challenge .animals{gap:5px;padding:7px}
 .playing .choice b{font-size:13px}
 .stagehead p{font-size:15px}
}
`
function desenho(host,conteudo,ativo,acao){
 const shadow=host.shadowRoot||host.attachShadow({mode:'open'})
 if(!shadow.firstChild)shadow.innerHTML='<style>'+css+extra+'</style><div class="playing"></div>'
 const tela=shadow.querySelector('.playing')
 tela.style.setProperty('--theme',games[m.g][3])
 tela.innerHTML=conteudo
 host.toggleAttribute('bloqueada',!ativo)
 tela.inert=!ativo
 tela.onclick=ativo?ev=>{
   const b=ev.target.closest('button[data-action]')
   if(!b||b.disabled)return
   const a=b.dataset.action,d={a,i:Number(b.dataset.i)}
   if(a==='fuel'){
    const pin=shadow.querySelector('#needle'),box=pin.parentElement.getBoundingClientRect(),p=pin.getBoundingClientRect()
    d.pos=Math.max(0,Math.min(100,100*(p.x+p.width/2-box.x)/box.width))
   }
   if(a==='alvo'||a==='alvo-centro'){
    const box=shadow.querySelector('.par-campo').getBoundingClientRect(),alvo=shadow.querySelector('.par-alvo').getBoundingClientRect()
    const centro=a==='alvo-centro'||!ev.detail
    const pct=n=>Math.max(0,Math.min(100,n))
    d.x=centro?50:pct(100*(ev.clientX-box.x)/box.width);d.y=centro?50:pct(100*(ev.clientY-box.y)/box.height)
    d.cx=pct(100*(alvo.x+alvo.width/2-box.x)/box.width)
    d.w=pct(100*alvo.width/box.width);d.h=pct(100*alvo.height/box.height)
   }
   acao(d)
 }:null
}
function render(host,g,nome,t,ativo,acao,animar=true){
 const venceu=!!t.pronto
 m={g,turn:{...t,team:0,idx:0},gol:3,defesa:1,dupla:t.mapa,logs:[{pts:t.estrelas}],names:[nome],fase:venceu?'won':'bonus'}
 const jogo=challenge(animar&&venceu).replaceAll(' pontos',' estrelas').replaceAll(' ponto',' estrela').replaceAll(' pts',' ★')
 desenho(host,jogo,ativo,acao)
}
function pista(host,g,xs,total){
 const n=xs.length
 m={g,n,qs:{length:total*n},names:xs.map(p=>p.nome),logs:xs.map((p,i)=>({team:i,pts:p.estrelas,passos:p.passos}))}
 desenho(host,pistaNova(true),false)
}
function capa(g){
 if(g<0)return '<img src="/raio.svg" alt="">'
 const r=rects[g].split(' ').map(Number)
 if(g===0){r[0]=795;r[2]=706}
 return '<svg class="poster" aria-hidden="true" viewBox="'+r.join(' ')+'" preserveAspectRatio="xMidYMid slice" overflow="hidden"><image width="1536" height="1024" href="/'+(g>6?'novos':'capas')+'.webp"/></svg>'
}
return {render,pista,capa,jogos:games.map(x=>x[0])}
