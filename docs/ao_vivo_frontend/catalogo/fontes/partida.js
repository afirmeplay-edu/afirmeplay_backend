let ticker=null,deadline=0,paused=false,storageWarning=false,afterShot=0;
const teamIndex=()=>m.turn?.team??((m.first+m.logs.length)%m.n);
const stats=(match,i)=>{const logs=match.logs.filter(l=>l.team===i);return {i,name:match.names[i],pts:logs.reduce((s,l)=>s+l.pts,0),ac:logs.filter(l=>l.ok).length,n:logs.length}};
const team=(ma,i)=>'<span class="team" style="--c:'+colors[i]+'"><i></i>'+e(ma.names[i])+'</span>';
function persist(){
 if(isHost)return;
 if(!write('partida',m)&&!storageWarning){write('partida',null);storageWarning=true;toast('Sem espaço para salvar. Mantenha esta aba aberta até o final.')}
}
function stopClock(){
 clearInterval(ticker);ticker=null;
 if(deadline&&m?.turn&&m.fase==='ask')m.turn.rest=Math.max(0,deadline-Date.now());
 deadline=0
}
function runClock(){
 if(!m.tempo||m.fase!=='ask'||paused)return;
 deadline=Date.now()+m.turn.rest;
 const tick=()=>{
 if(!m||!$('seconds')||!deadline)return;
 let time=Math.max(0,deadline-Date.now());$('seconds').textContent=Math.ceil(time/1000)+' s';clockTick(time);
 $('clock').classList.toggle('urgent',time<11000);
 if(time<=0)confirmAnswer(true)
 };
 ticker=setInterval(tick,150);tick()
}
function pause(){
 if(!m||page!=='play')return;
 stopClock();calar();paused=true;persist();
 pop('Partida pausada',mixer()+'<p>'+e(games[m.g][0])+' · '+m.logs.length+' de '+m.qs.length+' jogadas concluídas.</p><p class="muted">'+(isHost||storageWarning?'Mantenha a aba aberta. A partida está na memória desta sessão.':'Você pode continuar depois neste navegador, se o armazenamento local estiver disponível.')+'</p><div class="row actions">'+btn('leave','Ir para jogos','back')+btn('endask','Encerrar',null,'danger')+btn('resume','Continuar','play','blue')+'</div>','pausemenu')
}
function scoreBar(){
 return '<div class="scores '+(m.n>4?'many':'')+'">'+m.names.map((nm,i)=>{
 const s=stats(m,i);
 return '<div style="--c:'+colors[i]+'" class="score '+(i===teamIndex()?'active':'')+'">'+team(m,i)+'<b>'+s.pts+' <small>pts</small></b></div>'
 }).join('')+'</div>'
}
function bar(){
 let q=m.turn?m.qs[m.turn.idx]:null;
 const number=(m.turn?m.turn.idx:m.logs.length)+1;
 return '<div class="turnrow row between"><div class="row"><span class="pill">Jogada '+number+' de '+m.qs.length+'</span><b>Vez de '+team(m,teamIndex())+'</b></div>'+
 '<div class="row">'+(q?'<span class="muted">'+q.ano+'º ano · '+e(q.disciplina)+'</span>':'')+
 (m.fase==='ask'&&m.tempo?'<span id="clock" class="clock">'+ic('clock',18)+'<span id="seconds">'+Math.ceil(m.turn.rest/1000)+' s</span></span>':'')+'</div></div>'
}
function board(){
 const g=m.g,n=m.qs.length,corrida=g===2||g===6;
 const title=['Escolha uma bola','Escolha um presente','Escolha uma pista','Escolha uma estrela','Escolha uma ilha','Escolha uma trilha','Escolha um número','Escolha uma rodada','Escolha uma rodada','Escolha uma missão','Escolha uma trilha'][g];
 const col=n<=4?n:n<=6?Math.ceil(n/2):n<=8?4:n<=15?5:n<=24?6:8;
 const painel=corrida?pistaNova(true):'<div class="ilustra-jogo">'+art(g)+'<div><strong>'+games[g][0]+'</strong><span>'+games[g][1]+'</span></div></div>';
 const nums=range(n).map(i=>{
  const done=m.logs.find(l=>l.num===i);
  return '<button data-action="number" data-i="'+i+'" class="number '+(done?'used '+(done.ok?'done-ok':'done-no'):'')+'" '+(done?'disabled':'')+' aria-label="Número '+(i+1)+(done?(done.ok?', acerto':', erro'):'')+'">'+(done?ic(done.ok?'ok':'times',14):'')+(i+1)+'</button>'
 }).join('');
 return '<section class="board board-v2 jogo-'+g+(corrida?' corridas':'')+'">'+painel+'<div class="numeracao"><h1>'+title+'</h1><p>Toque em um número livre para abrir a questão.</p><div class="gridnums '+(n>24?'lots':'')+'" style="--cols:'+col+';--itens:'+n+'">'+nums+'</div></div></section><div class="row between boardfoot"><span>'+m.logs.length+' de '+n+' jogadas concluídas</span>'+btn('rules','Regras do jogo','help','link')+'</div>'
}
function fig(src,label){return '<button class="fig" data-action="image" aria-label="Ampliar '+e(label)+'"><img src="'+pic(src)+'" alt="'+e(label)+'">'+ic('zoom',18)+'</button>'}
function questionBody(q,locked,sel=-1){
 return '<div class="apoio4 '+(q.imagens?.length===1&&q.texto?'comfig ':'')+(q.disciplina===LP?'leitura':'calculo')+'">'+(q.texto?'<div class="passage">'+e(q.texto)+'</div>':'')+
 (q.imagens?.length?'<div class="figs">'+q.imagens.map((s,i)=>fig(s,'Imagem de apoio '+(i+1))).join('')+'</div>':'')+
 '</div><div class="qtxt">'+e(q.enunciado)+'</div><div class="opts">'+q.alternativas.map((a,i)=>{
 let ok=ABC[i]===q.gabarito,im=q.imagensAlternativas?.[i];
 return '<div class="alternative '+(locked?(ok?'correct':i===sel?'wrong':''):i===sel?'picked':'')+'"><button class="alt" data-action="ans" data-i="'+i+'" aria-pressed="'+(sel===i)+'" '+(locked?'disabled':'')+'><b>'+ABC[i]+'</b><span>'+e(a)+'</span>'+(locked&&ok?ic('ok'):'')+'</button>'+(im?fig(im,'Alternativa '+ABC[i]):'')+'</div>'
 }).join('')+'</div>'
}
function feedback(q,ok,head){
 return '<div class="feedback '+(ok?'right':'miss')+'" id="feedback" role="status"><h3>'+ic(ok?'ok':'book')+' '+e(head)+'</h3><p><b>Resposta '+q.gabarito+' • '+e(q.alternativas[ABC.indexOf(q.gabarito)])+'</b></p>'+(q.explicacao?'<p>'+e(q.explicacao)+'</p>':'')+(q.foco?'<small>'+e(q.foco)+'</small>':'')+'</div>'
}
function ask(){
 const t=m.turn,q=m.qs[t.idx],lock=m.fase==='explain',ok=t.ok;
 return '<section class="panel question '+(large?'large':'')+'"><div class="row between qmeta"><strong>Questão '+(t.num+1)+'</strong><span class="tag">'+e(codigos(q))+'</span></div>'+
 questionBody(q,lock,t.ans)+(lock?feedback(q,ok,ok?'Resposta correta!':t.timeout?'Tempo esgotado. Vamos revisar?':'Vamos revisar?'):'')+
 '<div class="row between qactions">'+(lock?'<strong>'+(ok?(m.g===6?'Avançou uma casa!':'Desafio liberado!'):'0 ponto nesta jogada')+'</strong>'+btn('continue',ok&&m.g!==6?games[m.g][4]:nextLabel(),'next','theme'):'<span class="muted">Marque uma alternativa e confirme.</span>'+btn('confirm','Confirmar resposta','ok','theme','','id="confirm" '+(t.ans<0?'disabled':'')))+'</div></section>'
}
function play(scroll=true,animate=false){
 stopClock();page='play';paused=false;
 const scene=m.fase==='board'?board():['ask','explain'].includes(m.fase)?ask():challenge(animate);
 screen('<div style="--theme:'+games[m.g][3]+'">'+scoreBar()+bar()+scene+'</div>','playing',scroll);
 persist();runClock();
 if(m.fase==='explain'&&scroll)requestAnimationFrame(()=>$('feedback')?.scrollIntoView({block:'nearest'}));
}
function openNum(i){
 if(m.fase!=='board'||m.logs.some(l=>l.num===i))return;
 m.turn={idx:m.logs.length,num:i,team:teamIndex(),ans:-1,rest:m.tempo*1000};
 m.fase='ask';ultimoTick=0;sfx('flip');play()
}
function mark(i){
 if(m.fase!=='ask'||paused)return;
 m.turn.ans=i;sfx('select',.75,.92+i*.08);
 document.querySelectorAll('.alt').forEach((b,k)=>{b.setAttribute('aria-pressed',String(i===k));b.parentElement.classList.toggle('picked',i===k)});
 $('confirm').disabled=false
}
function confirmAnswer(timeout=false){
 if(m?.fase!=='ask'||paused||!timeout&&m.turn.ans<0)return;
 if(deadline&&Date.now()>=deadline)timeout=true;
 stopClock();
 if(dlg.open)close();const t=m.turn,q=m.qs[t.idx];t.timeout=timeout;if(timeout)t.ans=-1;
 t.ok=ABC[t.ans]===q.gabarito;m.fase='explain';
 if(!t.ok||m.g===6)record(t.ok?1:0,t.ok?'Avanço':timeout?'Tempo esgotado':'Resposta incorreta');
 fx(t.ok);if(t.ok&&m.g===6){sfx('step');}play(false);if(t.ok&&m.g===6)celebrate();requestAnimationFrame(()=>$('feedback')?.parentElement.querySelector('.qactions').scrollIntoView({block:'nearest'}))
}
function record(pts,action){
 const t=m.turn;if(m.logs.length>t.idx)return;
 m.logs.push({idx:t.idx,num:t.num,id:m.qs[t.idx].id,team:t.team,ans:t.ans,ok:t.ok,timeout:t.timeout,pts,action})
}
function nextLabel(){return m.turn.idx+1===m.qs.length?'Ver resultado':'Próxima jogada'}
function goOn(){
 if(m.fase==='explain'&&m.turn.ok&&m.g!==6)return bonus();
 if(!['explain','won'].includes(m.fase)||m.logs.length<=m.turn.idx)return;
 calar();if(m.logs.length===m.qs.length)return finish();
 m.turn=null;m.fase='board';play();if(m.g===6)sfx('step',.64)
}
