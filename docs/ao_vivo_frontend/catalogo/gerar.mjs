/**
 * Monta a página dos onze jogos (equipes e individual do professor), sem nenhuma questão.
 * Execute node gerar.mjs. A saída é dist/jogos.html, ao lado deste arquivo.
 * O frontend preenche o bloco <script id="data"> com a resposta de POST /ao-vivo/equipe/questoes.
 */
import {readFileSync, writeFileSync, mkdirSync} from 'node:fs'
import {resolve,dirname} from 'node:path'
import {fileURLToPath} from 'node:url'
const destino=dirname(fileURLToPath(import.meta.url))
const pasta=resolve(destino,'fontes')
const ler=nome=>readFileSync(resolve(pasta,nome),'utf8')
const imagem=nome=>readFileSync(resolve(pasta,'arte',nome)).toString('base64')
const montar=arquivos=>arquivos.map(ler).join('\n')
function trocar(texto,trecho,novo){
 const partes=texto.split(trecho)
 if(partes.length!==2)throw Error('Versão do catálogo incompatível com a alteração em '+trecho)
 return partes[0]+novo+partes[1]
}

const estilos=`
.home .hero{width:100%;max-width:100%}
.av-faixa{display:grid;grid-template-columns:110px 1fr max-content;align-items:center;isolation:isolate;position:relative;overflow:hidden;gap:16px;border-radius:22px;color:#fff;padding:9px 30px 10px 18px;margin-top:21px;box-shadow:0 5px 16px #290d951e;background:radial-gradient(ellipse 76% 230% at 110% 120%,#db3fcb 0%,#852deb 41%,transparent 83%),linear-gradient(115deg,#1f36c0,#5532d6 47%,#692ce4)}
.av-faixa:before,.av-faixa:after{content:"";position:absolute;z-index:-1;pointer-events:none}
.av-faixa:before{width:500px;aspect-ratio:1;left:-171px;top:50%;transform:translateY(-50%);background:repeating-conic-gradient(from 6deg,#a4caff24 0deg,transparent 10deg,transparent 24deg);mask-image:radial-gradient(black 22%,transparent 61%)}
.av-faixa:after{inset:-35px -70px -35px auto;width:42%;transform:skew(-24deg);background:linear-gradient(90deg,transparent 1%,#ffffff12 1% 8%,transparent 8% 10%,#ffffff12 10% 12%,transparent 12% 20%,#fff1 20% 88%)}
.av-arte{width:100%;height:auto;display:block;overflow:visible}
.av-faixa h2{font-size:clamp(24px,2.15vw,31px);font-weight:800;letter-spacing:-.024em;text-shadow:0 2px 3px #1f1066aa}
.av-faixa p{font-size:16px;font-weight:600;color:#f5f3ff;line-height:1.35;margin-top:4px}
.av-acoes{display:flex;gap:12px;align-items:center}
.av-acoes .btn{font-size:16px;min-height:46px;white-space:nowrap;border-radius:13px;padding:0 19px}
.av-acoes .btn.glass,.av-acoes .btn.glass:hover:not(:disabled){background:#2e0b847a;border:1px solid #ffffffab;box-shadow:none}
.av-faixa button:focus-visible{outline-color:#fff}
.av-faixa+.sectionhead{margin-top:22px}
.btn.av-enviar,.btn.av-enviar:hover:not(:disabled){background:linear-gradient(120deg,#4a30ca,#7931c8);color:#fff;border-color:transparent;box-shadow:0 3px 0 #3c138e}
.btn.av-enviar:hover:not(:disabled){filter:brightness(1.12)}
.av-enviar svg{color:#ffe259}
.av-icone{display:flex;align-items:center;justify-content:center;border-radius:10px;width:110px;height:58px;flex-shrink:0;background:linear-gradient(125deg,#273bc6,#9535e5)}
.av-icone .av-arte{width:66px}
.av-passo{background:#f0ebff;color:#502599;font-weight:700;border-radius:10px;padding:12px}
@media(max-width:1040px){
 .av-faixa{grid-template-columns:84px 1fr max-content;gap:10px;padding:14px 22px 15px 10px}
 .av-faixa p{font-size:14.5px}
 .av-acoes .btn{font-size:15px;padding:0 14px;min-height:44px}
 .av-acoes .btn.glass svg{display:none}
}
@media(max-width:820px){
 .av-faixa{margin-top:15px;grid-template-columns:82px 1fr;gap:5px 15px;padding:10px 20px 14px 12px}
 .av-arte{grid-row:1/3}
 .av-faixa h2{font-size:23px}
 .av-faixa p{font-size:14px}
 .av-acoes{margin-top:5px}
 .av-acoes .btn{font-size:14px;min-height:39px;padding:0 13px}
 .av-faixa+.sectionhead{margin-top:14px}
}
@media(max-width:540px){
 .av-faixa{grid-template-columns:74px 1fr;gap:10px;padding:12px 15px 17px;margin-top:14px;border-radius:19px}
 .av-faixa>.av-arte{grid-row:auto;margin-left:-3px}
 .av-faixa h2{font-size:21px}
 .av-faixa p{font-size:13.5px;margin-top:3px}
 .av-acoes{gap:9px;grid-column:1/-1;margin:0}
 .av-acoes .btn{flex:1;min-height:40px;padding:0 6px;font-size:14px;gap:5px}
 .av-icone{width:75px}
 .bankcount>div{display:grid;grid-template-columns:1fr auto;width:100%}
 .bankcount .btn{padding:6px 8px}
 .bankcount [data-action="use"],.bankcount .av-enviar{grid-column:1/-1}
}
@media(max-width:370px){
 .av-faixa{grid-template-columns:58px 1fr;gap:8px;padding:11px 10px 15px}
 .av-acoes .btn{font-size:13px;padding:0 4px}
 .av-faixa h2{font-size:19px}
 .av-faixa p{font-size:13px}
 .bankcount .btn{font-size:13px}
}`

// As funções abaixo são incluídas na mesma IIFE do catálogo original.
const extensao=`
icons.raio='<path d="M13 2 4 14h7l-1 8 10-13h-7l1-7Z" fill="currentColor" stroke="currentColor" stroke-linejoin="round" stroke-width="1.6"/>';
const chaveSala='afirme:sala:itens';
const servidorSala=!isHost&&location.protocol==='http:'&&['127.0.0.1','localhost'].includes(location.hostname);
const dicaSala='Execute INICIAR_WINDOWS.cmd no computador do professor. Conecte a turma à mesma rede Wi-Fi e acesse o catálogo pelo servidor. Não é preciso ter acesso à internet.';
function arteSala(){
 return '<svg class="av-arte" viewBox="0 0 126 106" aria-hidden="true">'+
 '<defs><linearGradient id="av-ouro" x1=".25" y1="0" x2=".7" y2=".96"><stop stop-color="#fffcc5"/><stop offset=".33" stop-color="#ffe956"/><stop offset=".72" stop-color="#ffbf00"/><stop offset="1" stop-color="#ffeb53"/></linearGradient><linearGradient id="av-luz" x2=".6" y2="1"><stop stop-color="#e3ffff"/><stop offset=".54" stop-color="#83ecff"/><stop offset="1" stop-color="#1aa9ff"/></linearGradient></defs>'+
 '<ellipse cx="64" cy="99" rx="29" ry="4" fill="#160a7b" opacity=".42"/>'+
 '<g fill="none" stroke="url(#av-luz)" stroke-width="5" stroke-linecap="round"><path d="M25 24Q6 43 18 68M101 79Q122 60 109 35M33 34Q21 47 29 61M94 69Q105 55 98 42"/></g>'+
 '<path d="M43 15L88 12L73 41L97 40L42 100L53 60L31 63Z" fill="#e97704" stroke="#49169e" stroke-width="5" stroke-linejoin="round"/>'+
 '<path d="M43 15L88 12V18L74 41H97V46L42 100L40 95L55 59L31 63L29 56Z" fill="#eb8313" stroke="#ea7b16" stroke-width="2" stroke-linejoin="round"/>'+
 '<path d="M47 12L86 9L66 40L95 37L41 94L56 54L30 56Z" fill="url(#av-ouro)" stroke="#fff090" stroke-width="2.3" stroke-linejoin="round"/>'+
 '<path d="M47 12L86 9L74 20L50 22L34 51Z" fill="#fff" opacity=".65"/><path d="M66 40L95 37L81 45L61 46Z" fill="#fff1a5"/>'+
 '<path d="M56 54L62 52L41 94Z" fill="#fff68b"/><path d="M40 87L30 88L25 98L23 87L13 83L23 81L28 70L30 81Z" fill="#ffdf44"/>'+
 '<path d="M101 5L104 15L115 18L104 21L101 32L98 21L87 18L98 15Z" fill="white"/><path d="M8 20L11 25L17 26L11 28L8 34L6 28L0 26L6 25Z" fill="#65f7e3"/>'+
 '<g fill="#ffed55"><circle cx="120" cy="72" r="3"/><circle cx="34" cy="9" r="2.5"/></g><path d="M79 92L84 83L91 86L86 95" fill="#53f6dc"/></svg>'
}
function faixaSala(){
 if(single!==null)return '';
 return '<section class="av-faixa" aria-labelledby="av-titulo">'+arteSala()+'<div><h2 id="av-titulo">Desafio ao Vivo</h2><p>'+ (servidorSala?'11 jogos com bônus por estrela. Conecte a turma ao mesmo Wi-Fi.':'Para jogar em vários aparelhos sem internet, inicie o servidor local.') +'</p></div><div class="av-acoes">'+btn('bank','Escolher questões','bank','glass')+btn('av-abrir',servidorSala?'Criar sala':'Como iniciar',servidorSala?'plus':'help','sun')+'</div></section>'
}
function dicasAoVivo(){
 return single!==null?'':'<details><summary>Desafio ao Vivo</summary><p>'+dicaSala+'</p><p>Na página inicial, use <b>Criar sala</b> ou, no banco, escolha as questões e clique em <b>Desafio ao Vivo</b>. Selecione um dos 11 jogos ou o quiz clássico, filtre por nível, habilidade e descritor e sorteie até 40 questões. Os estudantes entram na sala pelos próprios aparelhos.</p></details>';
}
function botaoSala(n){
 if(single!==null)return '';
 const total=selected.size||n;
 return btn('av-enviar','Desafio ao Vivo · '+total,'raio','av-enviar minor','',total?'title="Usar '+total+(selected.size?' da seleção':' do filtro')+'"':'disabled')
}
function itensSala(){
 return selected.size ? bank.filter(q=>selected.has(q.id)) : filtered();
}
function avisoSala(titulo,detalhe,exportar){
 pop(titulo,'<p>'+detalhe+'</p>'+(exportar?'<p class="av-passo">Guarde as questões em JSON e importe o arquivo no painel do professor. O arquivo contém o gabarito e deve ficar com o professor.</p>':'')+'<div class="row actions">'+btn('close','Voltar')+(exportar?btn('av-json','Baixar questões em JSON','download','blue'):'')+'</div>')
}
function abrirSala(enviar){
 if(single!==null)return;
 const itens=enviar?itensSala():[];
 if(enviar&&!itens.length)return avisoSala('Sem questões','Escolha questões ou ajuste os filtros do banco.',false);
 if(isHost){
   const texto=enviar?'<p>1. Baixe as questões escolhidas. O arquivo inclui o gabarito, mantenha-o com o professor.</p>':'';
   const passo=enviar?'<p>2. Inicie <b>INICIAR_WINDOWS.cmd</b> no computador do professor. Abra o painel local abaixo e clique em <b>Importar Word ou JSON</b> para escolher o arquivo salvo.</p>':'<p>Inicie <b>INICIAR_WINDOWS.cmd</b> no computador do professor. Abra o painel local e conecte a turma à mesma rede Wi-Fi.</p><p>Para levar suas questões, vá a <b>Banco de questões</b>, selecione os itens e clique em <b>Desafio ao Vivo</b>.</p>';
   return pop('Preparar a competição',texto+passo+'<div class="row actions">'+(enviar?btn('av-json','Baixar questões em JSON','download','blue'):'')+'<a class="btn av-local" href="http://127.0.0.1:8787/professor" target="_blank" rel="noopener noreferrer">Abrir painel local</a></div>')
 }
 if(!servidorSala)return avisoSala('Inicie o servidor local','Este HTML abre os onze jogos em um aparelho. '+dicaSala,enviar);
 const oficiais=enviar&&itens.every(q=>iniciais.has(q));
 const dados=enviar?JSON.stringify(oficiais?{ids:itens.map(q=>q.id)}:itens):'';
 if(enviar&&new Blob([dados]).size>4*1024*1024)return avisoSala('Seleção acima de 4 MiB','A transferência direta aceita até 4 MiB. Reduza o número de questões, principalmente as que contêm imagens.',true);
 try{
   if(enviar)sessionStorage.setItem(chaveSala,dados);
   else sessionStorage.removeItem(chaveSala);
 }catch(erro){
   if(enviar)return avisoSala(erro.name==='QuotaExceededError'?'Espaço insuficiente no navegador':'Armazenamento bloqueado','Não foi possível transferir as questões nesta aba. Escolha menos itens ou ative o armazenamento de sessão no navegador.',true);
 }
 location.assign('/professor')
}
`

let jogo=montar(['compacto.js','word.js','interface.js','audio.js','banco.js','cenas.js','par.js','dupla.js','setup.js','partida.js','safari.js','desafios.js','resultados.js','acoes.js'])
jogo=trocar(jogo,'function home(){',extensao+'\nfunction home(){')
jogo=trocar(jogo,'const all=hero()+','const all=hero()+faixaSala()+')
jogo=trocar(jogo,"</li></ol>'+games.map","</li></ol>'+dicasAoVivo()+games.map")
jogo=trocar(jogo,"btn('use','Escolher jogo','game','minor blue')","btn('use','Escolher jogo','game','minor blue')+botaoSala(xs.length)")
jogo=trocar(jogo, "A seleção vale para qualquer jogo. Sem seleção manual, todas as questões do banco ficam disponíveis.", "A seleção vale para qualquer jogo. Sem seleção manual, Escolher jogo e Desafio ao Vivo usam o filtro atual.")
jogo=trocar(jogo,`'<div class="picker">'+games.map`,`'<div class="picker"><button data-action="av-enviar" '+(itensSala().length?'':'disabled')+'><span class="av-icone">'+arteSala()+'</span><b>Desafio ao Vivo</b>'+ic('next')+'</button>'+games.map`)
jogo=trocar(jogo,'function handle(a,i,el,ev){',`function handle(a,i,el,ev){
 if(a==='av-abrir'||a==='av-enviar')return abrirSala(a==='av-enviar');
 if(a==='av-json'){jsonFile(itensSala(),'AfirmePlay_Desafio_ao_Vivo');if(!isHost)close();return}`)

jogo=trocar(jogo,'@@marca@@',imagem('logo.png'))
const sons=Object.fromEntries(['engine','rocket','shot','splash','explosion','cheer'].map(k=>[k,readFileSync(resolve(pasta,'sons',k+'.wav')).toString('base64')]))
jogo=trocar(jogo,'@@sons@@',JSON.stringify(sons))
const partes={
 reg:imagem('Nunito_400Regular.ttf'),bold:imagem('Nunito_700Bold.ttf'),css:montar(['layout.css','partida.css','mobile.css'])+estilos+montar(['modernizar.css','cenas.css','par.css','dupla.css']),
 penCss:ler('penalti.css'),pen:ler('penalti.js'),art:imagem('capas.webp'),novos:imagem('novos.webp'),js:jogo,ofl:ler('arte/OFL.txt')
}
let template=ler('layout.html')
for(const [campo,valor] of Object.entries(partes))template=trocar(template,'@@'+campo+'@@',valor)
const dados=JSON.stringify({sistema:true,questoes:[],nome:'AfirmePlay',key:'sistema'})
mkdirSync(resolve(destino,'dist'),{recursive:true})
writeFileSync(resolve(destino,'dist/jogos.html'),trocar(template,'@@data@@',dados))
console.log('Página dos jogos gerada em dist/jogos.html.')
