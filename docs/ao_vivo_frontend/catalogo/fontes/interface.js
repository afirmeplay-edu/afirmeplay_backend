const $=s=>document.getElementById(s), root=$('root'), dlg=$('modal');
const e=t=>String(t??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const texto=(t,max=25000)=>String(t??'').trim().slice(0,max);
const rnd=n=>Math.floor(Math.random()*n);
const shuffle=a=>{let b=a.slice();for(let i=b.length-1;i>0;i--){const j=rnd(i+1);[b[i],b[j]]=[b[j],b[i]]}return b};
const range=n=>Array.from({length:n},(_,i)=>i);
const uniq=a=>[...new Set(a)];
const icons={
 ball:'<circle cx="12" cy="12" r="10"/><path d="M12 7 7 11l2 5h6l2-5Z" fill="currentColor"/><path d="M12 2v5M2 9l5 2M6 20l3-4m9 4-3-4m7-7-5 2" stroke-width="1.6"/>',
 gift:'<path d="M3 8h18v5H3ZM5 13v8h14v-8M12 8v13m0-13C1 8 5-2 10 4l2 4Zm0 0c11 0 7-10 2-4Z"/>',
 flag:'<path d="M4 22V4c6-5 10 4 16-1v12c-6 5-10-4-16 1m0-8c6-5 10 4 16-1M4 12c6-5 10 4 16-1M9 3v12m6-10v11"/>',
 gem:'<path d="m2 9 5-5h10l5 5-10 12zM2 9h20M12 4 8 9l4 12 4-12Z"/>',
 paw:'<path d="M8 14c2-5 6-5 8 0 6 5 2 9-2 6l-2-.5-2 .5c-4 3-8-1-2-6Z" fill="currentColor"/><ellipse cx="8.4" cy="5.4" rx="1.7" ry="2.6"/><ellipse cx="15.6" cy="5.4" rx="1.7" ry="2.6"/><ellipse cx="3.6" cy="10.5" rx="1.5" ry="2.2"/><ellipse cx="20.4" cy="10.5" rx="1.5" ry="2.2"/>',
 play:'<path d="M6 4.7a1.8 1.8 0 0 1 2.8-1.5l12 7.3a1.75 1.75 0 0 1 0 3l-12 7.3A1.8 1.8 0 0 1 6 19.3Z" fill="currentColor" stroke="none"/>',
 game:'<path d="M7.5 5h9c3 0 4.3 2 4.9 5l1.1 7a2.5 2.5 0 0 1-4.3 2L15 15.7H9L5.8 19a2.5 2.5 0 0 1-4.3-2l1.1-7C3.2 7 4.5 5 7.5 5Z"/><path d="M6 10.5h4M8 8.5v4M15.2 11.4h.1M17.6 9.2h.1"/>',
 bank:'<ellipse cx="12" cy="5.2" rx="8.7" ry="3.3"/><path d="M3.3 5v13.6c0 4.6 17.4 4.6 17.4 0V5M3.3 11.8c0 4.5 17.4 4.5 17.4 0"/>',
 chart:'<path d="M4 20V10M12 20V4M20 20v-7" stroke-width="3.5"/>',
 trophy:'<path d="M7 3h10v6c0 9-10 9-10 0zM7 5H2c0 5 1 7 5.7 7M17 5h5c0 5-1 7-5.7 7M12 16v5m-4 0h8"/>',
 audio:'<path d="M11 3 5.5 8H2v8h3.5l5.5 5zM15 8c2 2.2 2 5.8 0 8m3-11c4.3 4.5 4.3 9.5 0 14"/>',
 silent:'<path d="M11 3 5.5 8H2v8h3.5l5.5 5zM16 9l6 6m0-6-6 6"/>',
 full:'<path d="M3 9V4a1 1 0 0 1 1-1h5M15 3h5a1 1 0 0 1 1 1v5m0 6v5a1 1 0 0 1-1 1h-5m-6 0H4a1 1 0 0 1-1-1v-5"/>',
 download:'<path d="M12 2v13m-5-5 5 5 5-5M3 15v4a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-4"/>',
 upload:'<path d="M12 16V3m-5 5 5-5 5 5M3 15v4a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-4"/>',
 times:'<path d="m5 5 14 14M19 5 5 19"/>',plus:'<path d="M4 12h16M12 4v16"/>',
 help:'<circle cx="12" cy="12" r="9.5"/><path d="M9 9a3.05 3.05 0 1 1 5.3 2.1c-1 .8-2.3 1.1-2.3 2.9m0 3h.01"/>',
 clock:'<circle cx="12" cy="12" r="9.5"/><path d="M12 6v6l4 2"/>',
 back:'<path d="M21 12H3m7-7-7 7 7 7"/>',next:'<path d="M3 12h18m-7-7 7 7-7 7"/>',
 ok:'<path d="m4 12 5 5 11-11" stroke-width="3"/>',
 book:'<path d="M12 6Q7 3 2 5v15q5-2 10 1 5-3 10-1V5q-5-2-10 1v15"/>',
 pause:'<path d="M8 5v14M16 5v14" stroke-width="4"/>',resume:'<path d="M3 5v6h6M3.5 11a9 9 0 1 1 1.4 6"/>',
 cloud:'<path d="M6 18a5 5 0 1 1 .6-10 6.7 6.7 0 0 1 13 2A4 4 0 0 1 19 18h-1M12 12v10m-3-3 3 3 3-3"/>',
 people:'<circle cx="9" cy="8" r="3.5"/><path d="M2 20c0-8 14-8 14 0M16 5a3 3 0 0 1 0 6m2 3q4 1 4 6"/>',
 star:'<path fill="currentColor" d="m12 2 3 6 7 1-5 5 1 7-6-3-6 3 1-7-5-5 7-1z"/>',
 zoom:'<circle cx="10" cy="10" r="7"/><path d="m15 15 6 6M7 10h6m-3-3v6"/>',
 edit:'<path d="M3 21l5-1L21 7l-4-4L4 16zM14 6l4 4"/>',print:'<path d="M6 8V3h12v5M6 17H3V8h18v9h-3M6 14h12v7H6zm11-3h.1"/>',
 list:'<rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/>'
};
function ic(k,w=21){return '<svg aria-hidden="true" width="'+w+'" height="'+w+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">'+icons[k]+'</svg>'}
function btn(action,label,ico,cls='',i='',attr=''){return '<button type="button" data-action="'+action+'" data-i="'+e(i)+'" class="btn '+cls+'" '+attr+'>'+(ico?ic(ico):'')+label+'</button>'}
const ib=(a,label,ico,i='',cl='')=>btn(a,'',ico,'square '+cl,i,'title="'+e(label)+'" aria-label="'+e(label)+'"');
const opt=(v,label,sel)=>'<option value="'+e(v)+'" '+(String(v)===String(sel)?'selected':'')+'>'+e(label)+'</option>';
const field=(label,id,content,attrs='')=>'<label class="field">'+label+'<select id="'+id+'" '+attrs+'>'+content+'</select></label>';
const colors=['#2755e6','#e53d5f','#078665','#b85300','#8142d4','#007598','#ae2784','#53607e'];
const games=[
 ['Copa do Conhecimento','Acerte e cobre um pênalti!','Em cada acerto, escolha um canto para chutar. O goleiro defende um dos três lados por sorteio. Defina os pontos do gol e da defesa antes de jogar.','#1851d9','Cobrar pênalti','Copa_do_Conhecimento'],
 ['Natal do Conhecimento','Descubra os presentes surpresa.','Depois de acertar, abra um dos quatro sacos. Eles escondem 0, 1, 2 e 3 pontos em ordem aleatória. Mesmo um saco vazio conta como acerto no relatório.','#bb2944','Escolher um saco','Natal_do_Conhecimento'],
 ['Corrida do Saber','Acelere até a linha de chegada.','A cada acerto, avance uma casa com segurança ou use o turbo. Com o turbo, duas de três pistas avançam duas casas e uma faz o carro parar. Vence quem for mais longe.','#c74a0d','Acelerar','Corrida_do_Saber'],
 ['Missão Espacial','Abasteça o foguete e decole.','Acerte e pare o marcador para abastecer o foguete. O centro vale 3 pontos, a faixa azul vale 2 e as bordas valem 1. Também é possível garantir 2 pontos sem testar os reflexos.','#703cd8','Abastecer o foguete','Missao_Espacial'],
 ['Ilha do Tesouro','Encontre o baú mais valioso.','Depois de acertar, abra um baú e decida se guarda as moedas ou troca o conteúdo por outro baú ainda fechado. Os três baús contêm 1, 2 e 4 moedas, em ordem aleatória.','#037891','Explorar os baús','Ilha_do_Tesouro'],
 ['Safári da Memória','Encontre os pares de animais.','Cada resposta correta garante um ponto. Memorize os seis cartões antes de virá-los. Encontre um par de animais em uma tentativa para ganhar mais dois pontos.','#087e56','Memorizar os animais','Safari_da_Memoria'],
 ['Gincana Escolar','Avance uma casa por acerto.','A turma joga em rodízio. Cada resposta correta leva a equipe uma casa adiante. Acompanhe a pista e o relógio. Vence quem tiver mais acertos ao final.','#2850c7','Continuar','Gincana_Escolar'],
 ['Roleta do Saber','Gire e descubra seus pontos.','Cada resposta correta dá direito a um giro. A roleta desacelera e a seta marca de 1 a 5 pontos.','#7735d6','Girar a roleta','Roleta_do_Saber'],
 ['Tiro ao Alvo','Acerte o centro em movimento.','Toque na área do alvo para lançar um dardo. Pelo teclado, acione o botão quando o alvo passar pela mira central. As cinco regiões valem de 1 a 5 pontos. Se errar o alvo, ainda recebe 1 ponto pela questão.','#b74009','Mirar no alvo','Tiro_ao_Alvo'],
 ['Batalha Naval','Use o radar e encontre a frota.','Escolha uma coordenada. As margens contam as partes dos navios ainda ocultas em cada linha e coluna. Água vale 1 ponto, atingir um navio vale 3 e afundá-lo, 5. A frota se renova após os três navios afundarem.','#026da6','Ir ao radar','Batalha_Naval'],
 ['Campo Minado','Leia as pistas e evite as minas.','Cada número indica as minas nas casas vizinhas, incluindo diagonais e minas já encontradas. Uma casa segura vale 3 pontos e uma mina, 1. O mapa se renova ao revelar todas as minas ou todas as casas seguras.','#157659','Explorar o campo','Campo_Minado']
];
const rects=['0 0 1536 415','1 417 510 286','513 417 510 286','1025 417 510 286','1 705 510 318','513 705 510 318','1025 705 510 318','2 2 764 508','770 2 764 508','2 514 764 508','770 514 764 508'];
function art(i,cls=''){return '<svg aria-hidden="true" class="art a'+i+' '+cls+'" viewBox="'+rects[i]+'" preserveAspectRatio="'+(i?'xMidYMid slice':'none')+'" overflow="hidden"><use href="#sheet'+(i>6?'2':'')+'"/></svg>'}
const logo='<img src="data:image/png;base64,@@marca@@" alt="Afirme Play" class="marca-afirme">';
let seed=JSON.parse($('data').textContent),scope=seed.key||'geral',single=seed.single??null;
const isHost=!!seed.sistema, prefix='afp:jogos:v1:'+scope+':';
function read(k,d){try{return JSON.parse(localStorage.getItem(prefix+k))??d}catch{return d}}
function write(k,v){try{if(v==null)localStorage.removeItem(prefix+k);else localStorage.setItem(prefix+k,JSON.stringify(v));return true}catch{return false}}
let sound=read('som',true),ctx,toastTimer,page='home',result=null,history= isHost?[]:read('resultados',[]),m=isHost?null:read('partida',null),large=read('ampliar',false);
function toast(t){$('toast').textContent=t;$('toast').classList.add('show');clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').classList.remove('show'),3600)}
function pop(title,html,cl=''){dlg.className=cl;dlg.innerHTML='<div class="dlghead"><h2 id="dlgtitle">'+e(title)+'</h2>'+ib('close','Fechar','times')+'</div><div class="dlgbody">'+html+'</div>';if(!dlg.open)dlg.showModal();dlg.scrollTop=0}
function close(){dlg.close()}
function head(){
 let playing=page==='play';
 return '<header><div class="shell top"><button class="logo" data-action="'+(playing?'pause':'home')+'" aria-label="AfirmePlay, início">'+logo+'</button>'+
 (playing?'<div class="playingname">'+e(games[m.g][0])+'</div>':'<nav aria-label="Menu principal">'+[['home','Jogos','game'],['bank','Banco de questões','bank'],['history','Resultados','chart']].map(([k,t,icon])=>btn(k,t,icon,'navbtn '+(page===k||page==='result'&&k==='history'?'on':''))).join('')+'</nav>')+
 '<div class="tools">'+(playing?ib('zoomtext',large?'Fonte normal':'Ampliar texto','zoom'):'')+ib('sound',sound?'Desativar som':'Ativar som',sound?'audio':'silent')+ib('full','Alternar tela cheia','full')+(playing?btn('pause','Pausar','pause','minor pause'):'')+'</div></div></header>'
}
function screen(body,cl='',scroll=true){
 root.innerHTML=head()+'<main class="shell '+cl+'">'+body+'</main>';
 if(scroll)window.scrollTo(0,0);
}
function hero(){
 return '<section class="hero">'+art(0)+'<div class="heroinfo"><h1><span>Copa do</span>Conhecimento</h1><div class="heroacts">'+btn('setup','Jogar agora','play','sun',0)+btn('savegame','Baixar jogo','download','glass',0)+'</div></div></section>'
}
function card(i){
 const g=games[i];return '<article class="gamecard" style="--gcor:'+g[3]+'"><button class="cardplay" data-action="setup" data-i="'+i+'" aria-label="Jogar '+g[0]+'"><div class="cover">'+art(i)+'</div><div class="caption"><span><strong>'+g[0]+'</strong><small>'+g[1]+'</small></span><i>'+ic('play',23)+'</i></div></button>'+ib('savegame','Baixar '+g[0],'download',i,'float')+'</article>'
}
function home(){
 page='home';const resume=m?'<div class="resume row between"><strong>'+e(games[m.g][0])+' · '+m.logs.length+' de '+m.qs.length+' jogadas concluídas</strong>'+btn('resume','Retomar partida','play','blue')+'</div>':'';
 const all=hero()+'<div class="row between sectionhead newhead"><h2>'+ic('star',26)+'Novos jogos</h2>'+btn('help','Como jogar','help','link')+'</div><div class="shelf shelf-new">'+[7,8,9,10].map(card).join('')+'</div><div class="row between sectionhead"><h2>'+ic('game',27)+'Mais jogos</h2>'+mixer()+'</div><div class="shelf">'+range(6).map(i=>card(i+1)).join('')+'</div>';
 const one=single===0?hero():'<section class="one" style="--theme:'+games[single??1][3]+'">'+art(single??1)+'<div><h1>'+games[single??1][0]+'</h1><p>'+games[single??1][2]+'</p>'+btn('setup','Jogar agora','play','sun',single)+'</div></section>';
 screen(resume+(single===null?all:one)+'<footer class="row between"><span>AfirmePlay &nbsp; • &nbsp; Jogos do Conhecimento</span>'+btn('downloadall',single===null?'Baixar catálogo offline':'Baixar cópia','download','link')+'</footer>','home');
}
function help(){
 pop('Como jogar',mixer()+'<ol class="guide"><li>Escolha o jogo, o ano, as questões e as equipes. Combine o descritor com uma ou mais habilidades para praticar um conteúdo específico. Ajuste o volume acima ou pause a partida para mudar o som. Para jogar sem internet, use <b>Baixar jogo</b> e abra o HTML salvo no navegador.</li><li>Em um único aparelho ou na projeção da sala, cada equipe escolhe um número livre. A questão é sorteada sem repetição. Selecione uma alternativa e confirme.</li><li>Confira a explicação. Um erro ou o fim do tempo vale zero. Quem acerta segue a regra do jogo. Ao fim, vence a maior pontuação. Empates dividem a colocação.</li></ol>'+games.map(g=>'<details><summary>'+g[0]+'</summary><p>'+g[2]+'</p></details>').join('')+'<p class="muted">Em Resultados, consulte os acertos por habilidade e por descritor, imprima o relatório ou baixe a planilha CSV. As equipes se revezam no mesmo aparelho.</p>')
}
