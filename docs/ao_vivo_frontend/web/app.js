'use strict';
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

'use strict';
const prof=location.pathname==='/professor', $=id=>document.getElementById(id);
const html=t=>String(t??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const letras='ABCDE', nfmt=n=>Number(n).toLocaleString('pt-BR');
let cfg={},acervo=[],origem='',base=[],estado=null,token='',codigo='',geracao=0,conexao=null,prova=null,fim=0,relogio=null,opRede=0,bloqueado=false,ocupado=false,nota=null;

// O professor conduz o som da sala. Os aparelhos dos alunos ficam silenciosos.
let canal,alvoSom,torcida,ato,ultSegundo=0;
let mudoSala=false,nivelSala=.76;
try{mudoSala=localStorage.getItem('afp:jogos:v1:catalogo:som')==='false';nivelSala=Number(localStorage.getItem('afp:jogos:v1:catalogo:volume')??76)/100;if(!nivelSala)nivelSala=.76}catch{}
function iniciarSom(){
 if(prof)window.Efeitos?.iniciar(!mudoSala,nivelSala);if(!prof||mudoSala)return;
 try{
  if(!canal){
   canal=new (window.AudioContext||window.webkitAudioContext)();
   alvoSom=canal.createGain();alvoSom.connect(canal.destination);alvoSom.gain.value=nivelSala;
   fetch('/torcida.wav').then(r=>r.arrayBuffer()).then(b=>canal.decodeAudioData(b)).then(w=>{torcida=w}).catch(()=>{})
  }
  if(canal.state==='suspended')canal.resume().catch(()=>{})
 }catch{}
}
function avisoSonoro(freq,fim,tempo,vol=.125){
 if(mudoSala||!prof||!canal||!alvoSom||document.hidden)return;
 const t=canal.currentTime,n=canal.createOscillator(),a=canal.createGain();
 n.frequency.setValueAtTime(freq,t);n.frequency.exponentialRampToValueAtTime(fim,t+tempo*.84);
 a.gain.setValueAtTime(0,t);a.gain.linearRampToValueAtTime(vol,t+.009);a.gain.exponentialRampToValueAtTime(.0001,t+tempo);
 n.connect(a);a.connect(alvoSom);n.start(t);n.stop(t+tempo+.012)
}
function somEtapa(){
 if(!prof||!estado)return;
 const proximo=[estado.codigo,estado.fase,estado.indice].join('/');
 if(ato===proximo)return;
 ato=proximo;ultSegundo=0;
 if(estado.fase==='pergunta')avisoSonoro(368,810,.36);
 if(estado.fase==='correcao')avisoSonoro(890,1210,.43);
 if(estado.fase==='final'&&!mudoSala&&canal&&torcida&&!document.hidden){
  const fonte=canal.createBufferSource();fonte.buffer=torcida;fonte.connect(alvoSom);fonte.start()
 }
}
if(prof){
 const s=document.createElement('script');s.src='/efeitos.js';s.onload=()=>{if(canal)window.Efeitos?.iniciar(!mudoSala,nivelSala)};document.head.append(s)
 document.addEventListener('pointerdown',iniciarSom,{passive:true});
 document.addEventListener('keydown',iniciarSom)
}
const icones={
 altofalante:'<path d="M2 9h4l6-5v16l-6-5H2zM16 8q4 4 0 8M19 5q6 7 0 14"/>',
 silencio:'<path d="M2 9h4l6-5v16l-6-5H2zM16 9l6 6M16 15l6-6"/>',
 voltar:'<path d="M21 12H3m7-7-7 7 7 7"/>',
 tela:'<path d="M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6"/>',
 sinal:'<path d="M2 8a15 15 0 0 1 20 0M5 12a10 10 0 0 1 14 0m-11 4a6 6 0 0 1 8 0m-4 4h.01"/>',
 tempo:'<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
 jogar:'<path d="m7 4 13 8-13 8Z" fill="currentColor"/>',
 abrir:'<path d="M3 16v4h18v-4m-9 0V3m-5 5 5-5 5 5"/>',
 baixar:'<path d="M3 16v4h18v-4m-9-1V2m-5 8 5 5 5-5"/>',
 grupo:'<circle cx="9" cy="8" r="3.5"/><path d="M2 20c0-8 14-8 14 0M16 5a3 3 0 0 1 0 6m2 3q4 1 4 6"/>',
 certo:'<path d="m4 12 5 5 11-11"/>',
 trofeu:'<path d="M7 3h10v6c0 9-10 9-10 0zM7 5H2c0 5 1 7 5.7 7M17 5h5c0 5-1 7-5.7 7M12 16v5m-4 0h8"/>',
 raio:'<path fill="currentColor" d="M11 2h7l-5 8h5L6 22l4-10H5z"/>',
 prox:'<path d="M3 12h18m-7-7 7 7-7 7"/>',
 livro:'<path d="M12 6Q7 3 2 5v15q5-2 10 1 5-3 10 1V6Q17 3 12 6v15"/>'
};
function ic(k,w=20){return '<svg aria-hidden="true" width="'+w+'" height="'+w+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">'+icones[k]+'</svg>'}
function btn(k,label,i='',cl='',attrs=''){return '<button data-acao="'+k+'" class="btn '+cl+'" type="button" '+attrs+'>'+(i?ic(i):'')+label+'</button>'}
function aviso(msg,fixo=false){
 clearTimeout(nota);$('noticia').textContent=msg;$('noticia').hidden=!msg;
 if(!fixo)nota=setTimeout(()=>{$('noticia').hidden=true},4300)
}
function popup(body){$('mensagem').innerHTML=body;if(!$('modal').open)$('modal').showModal()}
function topo(){
 $('ferramentas').innerHTML=(prof?(estado?'':'<a href="/jogos" class="link">'+ic('voltar')+' Jogos</a>'):'')+
 '<span class="online" id="status">'+ic('sinal',17)+(prof?'Professor':'Participante')+'</span>'+
 (prof?btn('som','',mudoSala?'silencio':'altofalante','quadrado','aria-label="'+(mudoSala?'Ativar som':'Desativar som')+'" title="'+(mudoSala?'Ativar som':'Desativar som')+'"'):'')+
 btn('tela','','tela','quadrado','aria-label="Tela cheia" title="Tela cheia"')
}
function mostrar(conteudo){$('app').innerHTML=conteudo;topo();window.scrollTo(0,0)}
const header=()=>prof?{'X-Painel':'professor'}:token?{'X-Jogador':token}:{};
async function api(path,body,op={}){
 const r=await fetch('/api/'+path,{headers:{...header(),...(body?{'Content-Type':'application/json'}:{})},cache:'no-store',method:body?'POST':'GET',body:body?JSON.stringify(body):undefined,...op})
 if(!r.ok){const d=await r.json().catch(()=>({}));let err=Error(d.erro||'Não foi possível completar a operação.');err.status=r.status;throw err}
 return path.startsWith('relatorio')||path.startsWith('qr?')?r.blob():r.json()
}
function guardar(k,v){try{if(v===null)sessionStorage.removeItem(k);else sessionStorage.setItem(k,JSON.stringify(v))}catch{}}
function ler(k){try{return JSON.parse(sessionStorage.getItem(k))}catch{return null}}
const arte='<img class="ilustra" src="/raio.svg" alt="">';
const rotulo='<div class="kicker">'+ic('raio',17)+' AFIRMEPLAY &nbsp; AO VIVO</div>';
const dicas='<div class="dicas"><div>'+ic('sinal')+'<span>Todos no mesmo Wi-Fi</span></div><div>'+ic('tempo')+'<span>Uma resposta por questão</span></div><div>'+ic('trofeu')+'<span>Até 1.000 pelo acerto + bônus do jogo</span></div></div>';
const titulo='<h1>Desafio <em>ao Vivo</em></h1>';
function entrada(pin=''){
 mostrar('<div class="login"><section class="banner mini">'+arte+titulo+'</section><form id="entrar" class="card"><h2>Entre na sala</h2><p>Use o código exibido pelo professor.</p><label>Código da sala<input id="pin" placeholder="000000" autocomplete="off" type="text" inputmode="numeric" maxlength="6" minlength="6" pattern="[0-9]{6}" required value="'+html(pin)+'"></label><label>Apelido ou equipe<input id="nome" maxlength="30" autocomplete="off" placeholder="Ex. Falcões" required></label><button class="btn azul total">'+ic('jogar')+' Entrar no jogo</button></form>'+dicas+'</div>')
 $('entrar').onsubmit=async ev=>{
  ev.preventDefault();if(ocupado)return;ocupado=true;
  try{
    const sala=$('pin').value.trim(),nome=$('nome').value.trim();
    const r=await api('entrar',{codigo:sala,nome});codigo=r.codigo;token=r.token;
    guardar('afirme:perfil',{codigo,token});history.replaceState(null,'','/?sala='+codigo);acompanhar()
  }catch(err){aviso(err.message)}finally{ocupado=false}
 }
}
function op(v,t){return '<option value="'+html(v)+'">'+html(t)+'</option>'}
const unicos=(list,k)=>[...new Set(list.map(q=>q[k]))].sort((a,b)=>String(a).localeCompare(String(b),'pt-BR'));
let escolhido=0,ultimaQtd=10,viaIds=false
const faixas=[[1,3],[0,3],[0,2],[1,3],[1,4],[1,3],[1,1],[1,5],[1,5],[1,5],[1,3]]
function pontosJogo(g){
 if(g<0)return ''
 const [a,b]=faixas[g],k=Number($('valorEstrela').value)
 return (a===b?'+'+a*k:'+'+a*k+' a +'+b*k)+' pontos'
}
function rotuloBonus(){
 $('quadroBonus').hidden=escolhido<0
 if(escolhido>=0)$('limiteBonus').textContent=pontosJogo(escolhido)+' por jogada'
}
function avisoBonus(v){
 if(v.jogo<0)return ''
 const [a,b]=faixas[v.jogo]
 return '<div class="rotuloBonus"><b>★ × '+v.valorEstrela+' pts</b><span>'+(a===b?'+'+v.valorEstrela:'Até +'+v.valorEstrela*b)+' na jogada</span></div>'
}
async function validarImportacao(lista){
 if(!Array.isArray(lista)||!lista.length||lista.length>10000||new Set(lista.map(q=>q.id)).size!==lista.length)throw Error('Use de 1 a 10.000 questões com identificadores distintos.')
 const ok=[]
 for(let k=0;k<lista.length;k+=200){
  const lote=lista.slice(k,k+200)
  const r=await api('validar',{questoes:lote})
  ok.push(...r.questoes)
 }
 return ok
}
const chaveD=q=>q.descritor?[q.referencia,q.disciplina,q.descritor].join(' · '):''
function atualizarFiltro(modo=''){
 if(modo==='ano'){
   const ds=unicos(acervo.filter(q=>!$('ano').value||q.ano==$('ano').value),'disciplina')
   $('disc').innerHTML=op('','Todos os componentes')+ds.map(d=>op(d,d)).join('')
 }
 const xs=acervo.filter(q=>porNivel(q,$('nivel').value)&&(!$('ano').value||q.ano==$('ano').value)&&(!$('disc').value||q.disciplina===$('disc').value))
 const muda=['ano','disc'].includes(modo), antes=muda?'':$('desc').value, habAntes=muda?'':$('hab').value
 const bate=(q,d)=>!d|| (d==='*'?!!q.descritor:chaveD(q)===d)
 if(muda||modo==='hab'||modo==='nivel'){
   const ds=new Map(xs.filter(q=>q.descritor&&(!habAntes||q.habilidade===habAntes)).map(q=>[chaveD(q),q]))
   $('desc').innerHTML=op('','Todos os itens')+(ds.size?op('*','Somente itens com descritor'):'')+[...ds].sort((a,b)=>a[0].localeCompare(b[0],'pt-BR',{numeric:true})).map(([k,q])=>op(k,q.descritor+' · '+(q.foco||'')+' · '+[q.referencia,q.disciplina].filter(Boolean).join(' · '))).join('')
   if((antes==='*'&&ds.size)||ds.has(antes))$('desc').value=antes
 }
 const filtro=xs.filter(q=>bate(q,$('desc').value))
 if(muda||modo==='desc'||modo==='nivel'){
   const hs=unicos(filtro,'habilidade')
   $('hab').innerHTML=op('','Todas as habilidades')+hs.map(h=>op(h,h)).join('')
   if(hs.includes(habAntes))$('hab').value=habAntes
 }
 base=filtro.filter(q=>!$('hab').value||q.habilidade===$('hab').value)
 const max=Math.min(base.length,40);$('qtd').max=max;$('qtd').value=Math.min(max,ultimaQtd)
 $('origem').textContent=origem+' · '+acervo.length+(acervo.length===1?' item':' itens')
 $('qtotal').textContent=base.length+' disponíveis neste filtro. Até '+max+' por partida.'
 $('criar').disabled=!max
}
const explicacoes=['Toque em um dos três setores para cobrar o pênalti.','Abra um saco e descubra quantas estrelas ganhou.','Escolha o avanço seguro ou acelere em uma das três pistas.','Pare o marcador na faixa amarela para decolar.','Abra um baú e escolha se quer guardar ou trocar.','Memorize as cartas, vire e encontre um par de animais.','Seu atleta avança uma casa a cada acerto. O movimento é automático.','Gire a roleta e descubra quantas estrelas ganhou.','Toque no centro do alvo em movimento.','Use as pistas nas bordas para encontrar os navios. O radar é individual.','Os números contam as minas vizinhas. Procure uma casa segura no seu mapa.']
function escolherJogo(g){
 escolhido=g;rotuloBonus()
 for(const b of document.querySelectorAll('[data-acao="modalidade"]'))b.setAttribute('aria-pressed',Number(b.dataset.g)===g?'true':'false')
 $('comoJogar').textContent=explicacoes[g]||'A sala exibe a correção e o ranking após cada questão.'
 $('tempoJogo').disabled=g===6||g<0
 $('caixaJogo').hidden=$('tempoJogo').disabled
}
function modalidades(){
 return '<aside class="card modalidades"><div class="row between"><h2>Escolha o jogo</h2><span class="tag">'+ic('sinal',15)+' Wi-Fi local</span></div><div class="gradeJogos">'+
 [...Arena.jogos,'Quiz clássico'].map((t,k)=>'<button type="button" data-acao="modalidade" data-g="'+(k===11?-1:k)+'"><span>'+Arena.capa(k===11?-1:k)+'</span><b>'+html(t)+'</b></button>').join('')+'</div><p id="comoJogar"></p></aside>'
}
function configuracao(){
 mostrar('<div class="cabecalhoVivo"><div><small>AFIRMEPLAY &nbsp; / &nbsp; COMPETIÇÃO EM SALA</small><h1>Desafio <em>ao Vivo</em></h1></div><p>Projete no computador. A turma responde e joga pelo celular ou tablet, sem internet.</p></div>'+
 '<div class="preparo">'+modalidades()+
 '<section class="card"><h2>Configurar competição</h2><div class="row between banco"><strong id="origem"></strong>'+btn('json','Importar Word ou JSON','abrir','discreto')+'<input id="arquivo" type="file" hidden accept="application/json,.json,.docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document"></div>'+
 '<form id="form"><label>Nome da sala<input id="titulo" value="Desafio da turma" maxlength="72" required></label><div class="duas"><label>Ano escolar<select id="ano">'+op('','Todos os anos')+unicos(acervo,'ano').map(a=>op(a,a+'º ano')).join('')+'</select></label><label>Componente<select id="disc"></select></label></div>'+
 '<label>Descritor ou habilidade SAEB<select id="desc"></select></label><div class="duas"><label>Habilidade BNCC<select id="hab"></select></label><label>Nível de aprendizagem<select id="nivel">'+op('','Todos os níveis')+(nivelLista(acervo).length?op('@','Com nível definido'):'')+nivelLista(acervo).map(n=>op(n,n)).join('')+(acervo.some(q=>!q.dificuldade)?op('-','Sem nível definido'):'')+'</select></label></div>'+
 '<div class="tempos"><label>Questões<input id="qtd" type="number" min="1" max="40" value="10" required></label><label>Resposta (s)<input id="tempo" type="number" min="5" max="300" step="1" value="30" required></label><label id="caixaJogo">Jogada (s)<input id="tempoJogo" type="number" min="10" max="120" step="1" value="25" required></label></div><small id="qtotal"></small>'+
 '<div class="valorJogo" id="quadroBonus"><label>★ Pontos por estrela<select id="valorEstrela"><option>5</option><option selected>10</option><option>15</option><option>20</option></select></label><span><strong id="limiteBonus"></strong><small>O bônus entra no ranking.</small></span></div>'+
 '<button id="criar" class="btn azul total">'+ic('jogar')+' Criar sala</button></form><div class="row between links"><a class="link" href="/jogos">Escolher questões no banco</a>'+btn('regra','Como pontua?','','linkbtn')+'</div></section></div>')
 if(origem==='Acervo AfirmePlay')$('ano').value='5'
 escolherJogo(escolhido)
 atualizarFiltro('ano')
 $('nivel').onchange=()=>atualizarFiltro('nivel')
 $('valorEstrela').onchange=rotuloBonus
 $('ano').onchange=()=>atualizarFiltro('ano');$('disc').onchange=()=>atualizarFiltro('disc');$('hab').onchange=()=>atualizarFiltro('hab');$('desc').onchange=()=>atualizarFiltro('desc')
 $('qtd').onchange=()=>{if($('qtd').validity.valid)ultimaQtd=+$('qtd').value}
 $('arquivo').onchange=async ev=>{
  const f=ev.target.files[0];if(!f)return
  try{
   if(f.size>49000000)throw Error('Este arquivo excede 49 MB. Exporte um recorte menor no banco.');
   const esWord=/\.docx$/i.test(f.name);
   if(esWord&&typeof lerWordAfirme==='undefined')await new Promise((ok,fail)=>{const s=document.createElement('script');s.src='/word.js';s.onload=ok;s.onerror=()=>fail(Error('Confira a pasta do leitor Word.'));document.head.append(s)});
   const d=esWord?await lerWordAfirme(f):JSON.parse((await f.text()).replace(/^\uFEFF/,''));
   if(esWord&&d.avisos.length&&!confirm(d.avisos.slice(0,10).join('\n')+'\nUsar as '+d.questoes.length+' questões válidas?'))return;
   const lista=descompactar(d);
   acervo=await validarImportacao(lista);viaIds=false;origem='Arquivo importado';configuracao()
  }catch(err){aviso(err instanceof SyntaxError?'O arquivo não é um JSON válido.':err.message)}
 };
 $('form').onsubmit=async ev=>{
   ev.preventDefault();if(ocupado)return;
   const xs=base.slice(),n=+$('qtd').value;
   if(!n||n>xs.length)return;
   for(let j=xs.length-1;j>0;j--){const k=Math.floor(Math.random()*(j+1));[xs[j],xs[k]]=[xs[k],xs[j]]}
   ocupado=true;
   try{
    const lote=semRepetirTextos(xs,n)
    const r=await api('criar',{valorEstrela:+$('valorEstrela').value,titulo:$('titulo').value,segundos:+$('tempo').value,jogo:escolhido,duracaoJogo:$('tempoJogo').disabled?25:+$('tempoJogo').value,...(viaIds?{ids:lote.map(q=>q.id)}:{questoes:lote})});
    codigo=r.codigo;aviso('');acompanhar()
   }catch(err){aviso(err.message)}finally{ocupado=false}
 }
}
function desconectar(){
 clearTimeout(tempoProjecao);tempoProjecao=0;window.Efeitos?.parar()
 ++geracao;conexao?.abort();clearInterval(relogio);estado=null;codigo='';token='';guardar('afirme:perfil',null);
 if($('modal').open)$('modal').close();
 if(prof){opRede=0;inicio()}else{history.replaceState(null,'','/');entrada()}
}
async function acompanhar(){
 const atual=++geracao;conexao?.abort();let voltando=false;
 while(atual===geracao){
  conexao=new AbortController();
  let vigia;
  try{
   const response=await fetch('/api/acompanhamento?sala='+encodeURIComponent(codigo),{signal:conexao.signal,cache:'no-store',headers:header()})
   if([403,404].includes(response.status)){desconectar();aviso('Esta entrada não está mais ativa.');return}
   if(!response.ok)throw Error('Sem conexão');
   let leitor=response.body.getReader(),d=new TextDecoder(),temp='';
   while(atual===geracao){
    clearTimeout(vigia);const c=conexao;vigia=setTimeout(()=>c.abort(),19000)
    const {value,done}=await leitor.read();if(done)break;
    if(atual!==geracao)return;
    temp+=d.decode(value,{stream:true});let linhas=temp.split('\n');temp=linhas.pop();
    for(const linha of linhas){
      if(!linha.trim())continue;
      const r=JSON.parse(linha);
      if(r.saiu){desconectar();aviso(prof?'Sala encerrada.':'A sala foi fechada ou sua entrada foi removida.');return}
      if(r.pulso)continue;
      if(voltando){aviso('Conexão restabelecida.');voltando=false}
      if(r.contador!==undefined){if(estado){estado.respondidas=r.contador;contador()}continue}
      const trocar=estado?.fase!==r.fase||estado?.indice!==r.indice;
      estado=r;bloqueado=false;
      if(trocar&&$('modal').open)$('modal').close();
      if(!trocar&&r.fase==='jogo'&&$('palco')){if(r.fechado&&$('modal').open)$('modal').close();etapaJogo(false);continue}
      if(r.fase==='espera'&&prof&&!trocar&&$('nomes')){atualizarEspera();continue}
      renderizar()
    }
   }
  }catch(err){if(atual!==geracao)return;console.warn('Atualizando ligação com o servidor local.',err.message)}
  finally{clearTimeout(vigia)}
  if(atual===geracao){voltando=true;aviso('Reconectando à sala… Verifique o Wi-Fi.',true);await new Promise(ok=>setTimeout(ok,1200))}
 }
}
async function inicio(){
 try{
  if(prof){
   cfg=await api('config');
   if(cfg.codigo){codigo=cfg.codigo;acompanhar();return}
   const itens=ler('afirme:sala:itens');
   viaIds=!itens?.length
   try{
    if(viaIds){
     acervo=(await api('acervo?resumo=1')).questoes
     origem='Acervo AfirmePlay'
     if(itens?.ids?.length){
      const ids=new Set(itens.ids)
      acervo=acervo.filter(q=>ids.has(q.id))
      if(acervo.length!==ids.size)throw Error('O acervo mudou. Faça uma nova seleção no banco de questões.')
      origem='Seleção do banco'
     }
    }else{acervo=await validarImportacao(itens);origem='Seleção do banco'}
   }finally{guardar('afirme:sala:itens',null)}
   configuracao()
  }else{
   const query=new URLSearchParams(location.search).get('sala')||'',p=ler('afirme:perfil');
   if(p?.token&&(!query||query===p.codigo)){codigo=p.codigo;token=p.token;acompanhar()}
   else entrada(/^\d{6}$/.test(query)?query:'')
  }
 }catch(err){mostrar('<section class="card"><h2>Não foi possível abrir a sala</h2><p>'+html(err.message)+'</p>'+btn('repetir','Tentar novamente','prox','azul')+'</section>')}
}
function nomes(){
 return estado.participantes.map((p,i)=>'<button class="pessoa" data-acao="remover" data-i="'+i+'" title="Remover '+html(p.nome)+'"><i>'+html(Array.from(p.nome)[0].toUpperCase())+'</i><b>'+html(p.nome)+'</b><span aria-hidden="true">×</span></button>').join('')||'<p class="vazio">Os participantes aparecerão aqui quando entrarem na sala.</p>'
}
function atualizarEspera(){
 $('nomes').innerHTML=nomes();$('quantos').textContent=estado.quantidade;$('iniciar').disabled=!estado.quantidade
}
async function gerarQR(host){
 const img=$('qr');if(!img)return;
 try{
  const blob=await api('qr?sala='+codigo+'&rede='+encodeURIComponent(host));
  if(!img.isConnected)return;
  const uri=URL.createObjectURL(blob);img.onload=()=>URL.revokeObjectURL(uri);img.src=uri
 }catch{img.hidden=true;aviso('Use o endereço e o código da sala para entrar.')}
}
function endereco(){
 const r=cfg.redes[opRede];if(r)queueMicrotask(()=>gerarQR(r.host));return r?
 '<img class="qr" id="qr" alt="QR Code para entrar na sala">'+
 '<h3>Leia o QR Code</h3><p>ou abra no navegador</p><strong class="url">'+html(r.url)+'</strong>'+
 (cfg.redes.length>1?'<select aria-label="Escolher rede" id="rede">'+cfg.redes.map((x,i)=>'<option value="'+i+'" '+(i===opRede?'selected':'')+'>'+html(x.nome+' • '+x.host)+'</option>').join('')+'</select>':''):
 '<h3>Conecte o computador ao Wi-Fi da turma</h3><p>Atualize a página para gerar o QR Code. Para testar neste computador, abra outra aba em <b>'+html(location.origin)+'</b>.</p>'
}
function espera(){
 const v=estado;
 if(!prof){
  mostrar('<div class="login"><section class="banner mini">'+arte+'<h2>Você está na sala!</h2></section><section class="card centro"><b class="tag">Sala '+codigo+'</b><h2>'+html(v.eu.nome)+'</h2><p>'+html(v.nomeJogo)+'</p>'+avisoBonus(v)+'<p>'+html(v.titulo)+' · '+v.total+' questões</p><div class="aguarde"><i></i> Aguardando o professor</div></section>'+dicas+'</div>');return
 }
 mostrar('<div class="row between faixa">'+faixaJogo(v)+'<div class="row"><span class="tag">'+ic('livro')+v.total+(v.total===1?' questão':' questões')+'</span><span class="tag">'+ic('tempo')+v.segundos+' s</span>'+btn('descartar','Cancelar sala','','discreto')+'</div></div>'+
 '<div class="convite"><div class="banner pin"><h3>Código da sala</h3><strong>'+codigo.slice(0,3)+' '+codigo.slice(3)+'</strong><p>'+ic('sinal')+' Conecte-se ao mesmo Wi-Fi do professor.</p></div><section class="card acesso" id="acesso">'+endereco()+'</section></div>'+
 '<section class="card lista"><div class="row between"><h3>'+ic('grupo',24)+' Participantes <span id="quantos">'+v.quantidade+'</span></h3>'+btn('avancar','Iniciar competição','jogar','azul','id="iniciar" '+(v.quantidade?'':'disabled'))+'</div><div class="nomes" id="nomes">'+nomes()+'</div></section>')
}
function pontos(n){return nfmt(n)+' pts'}
function ranking(v,completo=false){
 const xs=completo?v.ranking:v.ranking.slice(0,5);
 if(!completo&&v.eu&&!xs.some(x=>x.nome===v.eu.nome))xs.push(v.eu);
 return '<section class="card placar"><h3>'+ic('trofeu',24)+(completo?' Classificação final':' Classificação parcial')+'</h3>'+xs.map(r=>'<div class="posicao '+(r.nome===v.eu?.nome?'destaque':'')+'"><strong>'+r.posicao+'º</strong><div><b>'+html(r.nome)+'</b><small>'+r.acertos+' de '+(v.indice+1)+' acertos'+(v.jogo>=0?' · '+r.estrelas+' ★':'')+'</small>'+(v.jogo>=0?'<small class="parcialBonus">'+nfmt(r.pontosRespostas)+' + '+nfmt(r.bonus)+' do jogo</small>':'')+'</div><b>'+pontos(r.pontos)+'</b></div>').join('')+'</section>'
}
function imagem(s,alt){
 return '<button data-acao="foto" class="foto"><img src="'+html(s)+'" alt="'+html(alt)+'"><b>Ampliar</b></button>'
}
function contador(){
 if(!$('contador'))return;
 $('contador').textContent=estado.respondidas+' de '+estado.quantidade+' respostas';
 $('barraVotos').style.width=(100*estado.respondidas/estado.quantidade)+'%';
 if(estado.respondidas===estado.quantidade)$('fechar').textContent='Mostrar correção'
}
function cartaoPergunta(v){
 const q=v.questao,cor=v.fase==='correcao',voto=v.eu?.resposta;
 const opcao=(a,i)=>{
  const letra=letras[i],selecionada=voto===letra,certa=letra===v.gabarito;
  const img=q.imagensAlternativas?.[i],porcentagem=cor?Math.round(100*v.contagens[i]/Math.max(1,v.respondidas)):0;
  const clicavel=!prof&&!voto&&!cor;
  return '<div class="alternativa a'+i+(cor?(certa?' certa':selecionada?' errada':''):selecionada?' marcou':'')+'"><button type="button" class="op" data-acao="votar" data-letra="'+letra+'" '+(clicavel?'':'disabled')+'><b>'+letra+'</b><span>'+html(a)+'</span>'+(certa||!cor&&selecionada?ic('certo',25):'')+'</button>'+
  (img?imagem(img,'Alternativa '+letra):'')+(cor?'<div class="votos"><span><i style="width:'+porcentagem+'%"></i></span><b>'+v.contagens[i]+' · '+porcentagem+'%</b></div>':'')+'</div>'
 };
 return '<article class="card pergunta"><div class="row between"><span class="tag">'+q.ano+'º ano · '+html(q.disciplina)+'</span><small>'+html([q.habilidade,q.descritor,q.referencia,q.dificuldade].filter(Boolean).join(' · '))+'</small></div>'+
 ((q.texto||q.imagens.length)?'<details class="apoio" '+(cor?'':'open')+'><summary>Material de apoio</summary><div class="miolo">'+
 (q.texto?'<div class="texto">'+html(q.texto)+'</div>':'')+
 (q.imagens.length?'<div class="fotos">'+q.imagens.map((s,i)=>imagem(s,'Material de apoio '+(i+1))).join('')+'</div>':'')+'</div></details>':'')+
 '<h2>'+html(q.enunciado)+'</h2>'+
 (!prof&&!cor?'<div class="orienta">'+(voto?ic('certo')+' Resposta '+voto+' recebida. Aguarde a correção.':'Toque uma vez para enviar sua resposta.')+'</div>':'')+
 '<div class="opcoes">'+q.alternativas.map(opcao).join('')+'</div>'+
 (cor?'<div class="feedback"><h3>'+ic('certo')+' Resposta correta · '+v.gabarito+'</h3>'+(v.explicacao?'<p>'+html(v.explicacao)+'</p>':'')+'<small>'+v.respondidas+' respostas · '+(v.quantidade-v.respondidas)+' sem resposta</small></div>':'')+'</article>'
}
function marcarTempo(){
 if(!$('tempoRestante'))return;
 const faltam=Math.max(0,fim-performance.now()),s=Math.ceil(faltam/1000);
 if(s>0&&s<=5&&ultSegundo!==s)avisoSonoro(s===1?1010:810,s===1?980:782,.17,.09);ultSegundo=s;
 $('tempoRestante').textContent=s+' s';
 $('tempoUI').classList.toggle('alerta',s<=5);
 $('progresso').style.width=Math.min(100,100*faltam/((estado.fase==='jogo'?estado.duracaoJogo:estado.segundos)*1000))+'%';
 if(!faltam){clearInterval(relogio);document.querySelectorAll('[data-acao="votar"]').forEach(el=>el.disabled=true)}
}
function rodada(){
 const v=estado,cor=v.fase==='correcao',ultima=v.indice+1===v.total;
 const eu=v.eu,acertou=eu&&v.gabarito===eu.resposta;
 let lateral='';
 if(cor)lateral='<aside>'+(prof?'<div class="card comandos">'+acoesCorrecao(v)+'</div>':'<div class="aguarde"><i></i> '+(acertou&&v.jogo>=0?'Aguarde a liberação do jogo':'Aguarde o professor')+'</div>')+ranking(v)+'</aside>';
 mostrar('<div class="row between faixa"><div class="nomeJogo">'+miniCapa(v)+'<div><small>'+html(v.nomeJogo)+' &nbsp;·&nbsp; PIN '+codigo+'</small><h2>'+(cor?'Correção':'Questão')+' '+(v.indice+1)+' de '+v.total+'</h2></div></div>'+
 (!cor?'<span id="tempoUI">'+ic('tempo',25)+'<b id="tempoRestante"></b></span>':'')+
 (!prof&&cor?'<strong class="retorno '+(acertou?'acerto':'')+'">'+(acertou?'Você acertou!':eu.resposta?'Você marcou '+eu.resposta:'Sem resposta')+' &nbsp; +'+pontos(eu.ganho)+'</strong>':'')+'</div>'+
 (!cor?'<div class="progresso"><i id="progresso"></i></div>':'')+
 (prof&&!cor?'<div class="row painelvotos"><b id="contador"></b><div><i id="barraVotos"></i></div>'+btn('fechar','Fechar questão','','discreto','id="fechar"')+'</div>':'')+
 (!prof?'<div class="row between eu"><b>'+html(eu.nome)+'</b><span>'+pontos(eu.pontos)+(cor?' · '+eu.posicao+'º lugar':'')+'</span></div>':'')+
 '<div class="'+(cor?'correcao':'')+'">'+cartaoPergunta(v)+lateral+'</div>')
 if(!cor){fim=performance.now()+Math.max(0,v.prazo-v.agora);marcarTempo();relogio=setInterval(marcarTempo,80);contador()}
}
function podio(v){
 const primeiros=v.ranking.filter(r=>r.posicao<=3);
 if(primeiros.length>3||primeiros.length<2||!primeiros[0].pontos)return '';
 return '<div class="podio">'+primeiros.map(p=>'<div class="lugar l'+p.posicao+'"><b>'+html(p.nome)+'</b><span>'+pontos(p.pontos)+'</span><strong>'+p.posicao+'º</strong></div>').join('')+'</div>'
}
function relatorioFinal(v){
 if(!prof||!v.balanco?.length)return ''
 const cab=['Ano e componente','Habilidade e nível','SAEB','Acertos','Erros','Em branco','Aproveitamento']
 return '<section class="card relFinal"><h2>Aprendizagem da turma</h2><p>Os menores percentuais aparecem primeiro. Cada participante conta uma vez por questão. As respostas em branco entram no total.</p><table><thead><tr>'+cab.map(c=>'<th>'+c+'</th>').join('')+'</tr></thead><tbody>'+v.balanco.map(r=>{
 const pct=Math.round(100*r.acertos/r.total)
 const dados=[r.ano+'º · '+html(r.disciplina)+'<small>'+r.itens+(r.itens===1?' questão':' questões')+'</small>',html(r.habilidade)+'<small>'+html(r.dificuldade||'')+'</small>',html(r.descritor||'Sem código')+'<small>'+html([r.referencia,r.foco].filter(Boolean).join(' · '))+'</small>',r.acertos,r.erros,r.ausentes,'<b>'+pct+'%</b><div class="barrinha"><i style="width:'+pct+'%"></i></div>']
 return '<tr>'+dados.map((d,i)=>'<td data-campo="'+cab[i]+'">'+d+'</td>').join('')+'</tr>'
 }).join('')+'</tbody></table></section>'
}
function resultado(){
 const v=estado;const lideres=v.ranking.filter(p=>p.posicao===1),titulo=lideres.length===1&&lideres[0].pontos?'Vitória de '+html(lideres[0].nome)+'!':lideres.length>1?'Empate na liderança!':'Partida concluída!';
 mostrar('<div class="encerrado"><section class="banner final">'+(podio(v)||arte)+'<div><div class="kicker">'+ic('trofeu')+' PLACAR FINAL</div><h1>'+titulo+'</h1><p>'+html(v.nomeJogo)+' · '+html(v.titulo)+' · '+(v.indice+1)+(v.indice===0?' questão':' questões')+'</p>'+(v.eu?'<h3>'+html(v.eu.nome)+' · '+v.eu.posicao+'º lugar · '+pontos(v.eu.pontos)+'</h3>':'')+'</div></section>'+
 '<div class="row finalbotoes">'+(prof?btn('csv','Baixar relatório CSV','baixar','azul')+btn('imprimir','Imprimir classificação')+btn('descartar','Nova sala','prox')+btn('catalogo','Voltar aos jogos','voltar','discreto'):btn('sair','Entrar em outra sala','voltar'))+'</div>'+ranking(v,true)+relatorioFinal(v)+'</div>')
}
// O palco do professor reproduz jogadas concluídas. Uma atualização do ranking
// não reinicia o marcador, as cartas ou o alvo nos aparelhos da turma.
let aguardaEnvio=false,projetada=-1,tempoProjecao=0
const miniCapa=v=>v.jogo<0?'':'<span class="miniCapa">'+Arena.capa(v.jogo)+'</span>'
const faixaJogo=v=>'<div class="nomeJogo">'+miniCapa(v)+'<div><small>'+html(v.titulo)+' · PIN '+codigo+'</small><h2>'+html(v.nomeJogo)+'</h2></div></div>'
function depois(v){
 const fim=v.indice+1===v.total
 return btn('avancar',fim?'Ver pódio':'Próxima questão','prox','azul total')+(fim?'':btn('finalizar','Finalizar agora','','linkbtn'))
}
function acoesCorrecao(v){
 if(v.jogo<0||!v.habilitados)return (v.jogo>=0?'<p>Ninguém acertou. Revise a questão com a turma.</p>':'')+depois(v)
 return '<div class="resumoBonus">'+miniCapa(v)+'<strong>'+html(v.nomeJogo)+'</strong></div>'+avisoBonus(v)+'<p>'+v.habilitados+(v.habilitados===1?' participante pode jogar.':' participantes podem jogar.')+'</p>'+btn('jogo',v.jogo===6?'Projetar pista':'Liberar jogadas','jogar','azul total')+btn('pular','Continuar sem jogar','','linkbtn')
}
function fila(v){
 if(!prof||v.jogo===6)return
 const campo=$('jogadas')
 if(campo.options.length===v.destaques.length+1)return
 for(let i=campo.options.length-1;i<v.destaques.length;i++){
   const r=v.destaques[i]
   campo.add(new Option(r.nome+' · +'+r.t.bonus+' pts',String(i)))
 }
}
function projetar(i,manual=false){
 const v=estado,r=v.destaques[i]
 if(!r||!prof||v.fase!=='jogo')return
 projetada=i
 Arena.render($('palco'),v.jogo,r.nome,r.t,false,null)
 $('quemJoga').textContent=r.nome+' · '+r.t.estrelas+' ★ · +'+r.t.bonus+' pts'
 window.Efeitos?.tocar(v.jogo,r.t)
 clearTimeout(tempoProjecao)
 tempoProjecao=setTimeout(()=>{
  tempoProjecao=0
  if(estado?.fase==='jogo'&&$('jogadas')?.value==='auto'&&estado.destaques.length-1>i)projetar(estado.destaques.length-1)
 },v.jogo===7?3300:2200)
}
async function minhaJogada(d){
 const v=estado,t=v?.minhaVez
 if(aguardaEnvio||!t||prof||t.pronto||v.fechado||v.fase!=='jogo')return
 aguardaEnvio=true
 try{await api('jogar',{...d,codigo,indice:v.indice,rev:t.revisao})}
 catch(e){aviso(e.message)}
 finally{aguardaEnvio=false}
}
function pistaViva(v,elemento){
 const lista=v.ranking.slice(0,6)
 if(v.eu&&!lista.some(r=>r.nome===v.eu.nome))lista[lista.length-1]=v.eu
 elemento.innerHTML='<div class="trilha"></div><div class="legendaPista">'+lista.map((p,k)=>'<span><b>'+(k+1)+'</b> '+html(p.nome)+'</span>').join('')+'</div>'
 Arena.pista(elemento.querySelector('.trilha'),v.jogo,lista,v.total)
}
function etapaJogo(nova){
 const v=estado,t=v.minhaVez,auto=v.jogo===6,aberta=!v.fechado
 if(nova){
  projetada=-1;aguardaEnvio=false
  mostrar('<div class="row between faixa linhaAoVivo">'+faixaJogo(v)+'<span id="tempoUI">'+ic('tempo',23)+'<b id="tempoRestante"></b></span></div><div class="progresso"><i id="progresso"></i></div>'+
   '<div class="areaViva"><section class="card palcoVivo"><div class="row between palcoTopo"><span class="tag" id="quemJoga"></span><strong id="jogaram"></strong></div>'+
   '<div id="bonusPessoal" role="status" hidden></div><div id="palco"></div><div id="trilhaCorrida"></div>'+
   (prof&&!auto?'<div class="reprise"><label>Projeção<select id="jogadas"><option value="auto">Automática · jogadas recentes</option></select></label>'+btn('reprise','Rever','jogar','discreto','id="rever"')+'</div>':'')+'</section>'+
   '<aside><div id="comandoJogo"></div><div id="rankingJogo"></div></aside></div>')
  if($('jogadas'))$('jogadas').onchange=()=>projetar($('jogadas').value==='auto'?estado.destaques.length-1:+$('jogadas').value,true)
 }
 const palco=$('palco')
 $('jogaram').textContent=v.concluidos+' de '+v.habilitados+' jogadas'
 $('rankingJogo').innerHTML=ranking(v)
 const comando=$('comandoJogo')
 if(nova||comando.dataset.fim!==String(v.fechado)){
   comando.dataset.fim=String(v.fechado)
   comando.innerHTML=prof?'<div class="card comandos">'+(aberta?btn('parar','Encerrar jogadas','','discreto total'):depois(v))+avisoBonus(v)+'</div>':''
 }
 if(!prof&&t?.pronto){
  const premio=$('bonusPessoal')
  if(premio.hidden){
   premio.hidden=false
   premio.innerHTML='<div><small>BÔNUS DO JOGO</small><strong>+'+pontos(t.bonus)+'</strong></div><span>'+t.estrelas+' ★ × '+v.valorEstrela+' pts<br>Rodada · '+pontos((v.eu.ganho||0)+t.bonus)+'</span>'
  }
 }
 if(auto){
   $('quemJoga').textContent=v.eu?(v.eu.ganho?'Você avançou uma casa!':'Confira o avanço da turma'):'Uma casa por acerto'
   pistaViva(v,palco)
   window.Efeitos?.tocar(6,{})
 }else if(prof){
   fila(v)
   $('rever').disabled=!v.destaques.length
   if(!v.destaques.length){
    $('quemJoga').textContent=aberta?'Aguardando a turma':'Sem jogadas'
    palco.innerHTML='<div class="capaEspera">'+Arena.capa(v.jogo)+'<h2>'+html(explicacoes[v.jogo])+'</h2></div>'
   }else if($('jogadas').value==='auto'&&!tempoProjecao&&projetada!==v.destaques.length-1)projetar(v.destaques.length-1)
 }else{
   $('quemJoga').textContent=v.eu.nome+' · '+v.eu.posicao+'º · '+pontos(v.eu.pontos)
   const id=[t?.revisao,t?.pronto,!t?.pronto&&v.fechado].join('/')
   if(nova||palco.dataset.chave!==id){
    palco.dataset.chave=id
    if(t&&(t.pronto||aberta))Arena.render(palco,v.jogo,v.eu.nome,t,!t.pronto&&aberta,minhaJogada)
    else {
     const recado=!t?'Acompanhe o placar. A jogada é liberada para quem acertou.':'O tempo de jogo acabou. Seus pontos pela resposta estão garantidos.'
     if(palco.shadowRoot)palco.shadowRoot.innerHTML=''
     const alvo=palco.shadowRoot||palco
     alvo.innerHTML='<div style="padding:2em 1em;text-align:center;font-weight:bold">'+recado+'</div>'
    }
   }
 }
 if(v.jogo===2&&v.fechado){
   $('trilhaCorrida').innerHTML='<h3>Casas percorridas pelos líderes</h3><div id="pistaFinal"></div>'
   pistaViva(v,$('pistaFinal'))
 }
 clearInterval(relogio)
 if(aberta){
  fim=performance.now()+Math.max(0,v.prazo-v.agora)
  marcarTempo();relogio=setInterval(marcarTempo,90)
 }else{
  $('tempoUI').classList.remove('alerta')
  $('tempoRestante').textContent='Fim da rodada'
  $('progresso').style.width='0%'
 }
}

function renderizar(){
 clearTimeout(tempoProjecao);tempoProjecao=0;window.Efeitos?.parar()

 somEtapa();
 clearInterval(relogio);
 if(estado.fase==='espera')espera();
 else if(estado.fase==='final')resultado();
 else if(estado.fase==='jogo')etapaJogo(true);
 else rodada()
}
async function controle(acao,extra={}){
 if(ocupado)return;
 ocupado=true;
 try{await api('controle',{codigo,acao,indice:estado.indice,fase:estado.fase,...extra})}
 catch(err){aviso(err.message)}finally{ocupado=false}
}
const confirmar=(acao,titulo,exp,rotulo,extra={})=>{
 prova={acao,extra};
 popup('<h2>'+html(titulo)+'</h2><p>'+html(exp)+'</p><div class="row">'+btn('cancelar','Voltar')+btn('sim',rotulo,'','azul')+'</div>')
}
document.addEventListener('click',async ev=>{
 const b=ev.target.closest('button[data-acao]');if(!b||b.disabled)return;
 const a=b.dataset.acao;
 try{
  if(a==='modalidade'){escolherJogo(+b.dataset.g);return}
  if(a==='jogo'){await controle('jogo');return}
  if(a==='pular'){confirmar('avancar','Continuar sem jogar?','Os acertos e os pontos por rapidez serão mantidos. Esta questão não valerá estrelas.','Continuar');return}
  if(a==='parar'){confirmar('encerrarJogo','Encerrar as jogadas?','Quem não terminou ficará sem estrelas nesta questão. Os pontos pela resposta estão garantidos.','Encerrar');return}
  if(a==='reprise'){projetar($('jogadas').value==='auto'?estado.destaques.length-1:+$('jogadas').value,true);return}
  if(a==='som'&&prof){mudoSala=!mudoSala;iniciarSom();if(alvoSom)alvoSom.gain.setTargetAtTime(mudoSala?0:nivelSala,canal.currentTime,.018);avisoSonoro(600,930,.23);topo();return}
  if(a==='json')$('arquivo').click();
  if(a==='regra')popup('<h2>Rapidez com precisão</h2><p>A resposta correta vale 500 pontos, mais até 500 pelo tempo restante. Em uma pergunta de 30 segundos, um acerto após 6 segundos vale 900 pontos. Após 24 segundos, vale 600.</p><p>Erros e questões sem resposta valem zero. Vale o horário de chegada ao computador do professor. Nos jogos, o professor libera a jogada após a correção. Cada estrela soma o valor escolhido ao ranking. Por exemplo, com 10 pontos por estrela, um acerto de 900 pontos e três estrelas rendem 930 pontos. Se os pontos totais empatarem, vence quem tiver mais estrelas. Se o empate continuar, a colocação é compartilhada.</p>');
  if(a==='tela'){if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen()}
  if(a==='repetir')location.reload();
  if(a==='avancar')await controle('avancar');
  if(a==='fechar'){
    if(estado.respondidas===estado.quantidade)await controle('fechar');
    else confirmar('fechar','Encerrar o tempo agora?','Quem ainda não respondeu ficará sem pontos nesta questão.','Mostrar correção')
  }
  if(a==='remover'){
    const p=estado.participantes[Number(b.dataset.i)];
    if(p)confirmar('remover','Remover '+p.nome+'?','O participante poderá entrar de novo enquanto a sala estiver aberta.','Remover',{token:p.token})
  }
  if(a==='finalizar')confirmar('finalizar','Finalizar a competição?','O resultado considera somente as questões já corrigidas.','Ver pódio');
  if(a==='descartar'||a==='catalogo')confirmar(a,'Fechar esta sala?',estado.fase==='final'?'Guarde o CSV antes de fechar. O servidor apagará o placar desta sala.':'Todos os participantes sairão da sala.','Fechar sala');
  if(a==='cancelar')$('modal').close();
  if(a==='sim'){
    $('modal').close();
    if(prova.acao==='catalogo'){await controle('descartar');location.assign('/jogos')}
    else await controle(prova.acao,prova.extra)
  }
  if(a==='foto')popup('<img class="grande" alt="Imagem ampliada" src="'+html(b.querySelector('img').src)+'">');
  if(a==='votar'){
    if(estado.fase!=='pergunta'||bloqueado||estado.eu?.resposta||prof)return;
    const atual=estado.indice;
    bloqueado=true;
    document.querySelectorAll('.op').forEach(x=>x.disabled=true);
    try{await api('responder',{codigo,indice:atual,letra:b.dataset.letra})}
    catch(err){
      if(estado?.fase==='pergunta'&&estado.indice===atual&&!estado.eu?.resposta){bloqueado=false;document.querySelectorAll('.op').forEach(x=>x.disabled=false);aviso(err.message)}
    }
  }
  if(a==='csv'){
    const blob=await api('relatorio?sala='+codigo);
    const link=document.createElement('a');link.download='AfirmePlay_Sala_'+codigo+'.csv';link.href=URL.createObjectURL(blob);document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(link.href),12000)
  }
  if(a==='imprimir')window.print();
  if(a==='sair')desconectar()
 }catch(err){aviso(a==='tela'?'O navegador não liberou a tela cheia.':err.message)}
});
document.addEventListener('change',ev=>{if(ev.target.id==='rede'){opRede=+ev.target.value;$('acesso').innerHTML=endereco()}});
$('noticia').hidden=true;
inicio()
