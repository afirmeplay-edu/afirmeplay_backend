function bonus(){
 const t=m.turn;m.fase='bonus';
 t.hidden=[rnd(3),shuffle([0,1,2,3]),shuffle([0,2,2]),null,shuffle([1,2,4]),shuffle(['🐒','🐘','🦁','🐒','🐘','🦁'])][m.g];
 t.reveal=true;t.picks=[];t.open=-1;
 if(m.g===7||m.g===8)parStart();
 if(m.g===9||m.g===10)duplaStart();
 if(m.g===9)sfx('sonar');else if(m.g===1)sfx('bell',.49);else sfx('start',.62);
 play()
}
function sack(i){
 const c=['#da2945','#058662','#c33b6e','#1769c1'][i],v=m.turn;
 const value=m.fase==='won'?v.hidden[i]:i+1;
 return '<svg class="sack" viewBox="0 0 140 146" aria-hidden="true"><ellipse cx="70" cy="132" rx="56" ry="9" fill="#47213c21"/><path d="M53 40 34 17Q40 6 61 12Q72 20 91 9L105 14 85 42Q127 67 128 102Q128 139 70 135Q6 140 12 97Q14 69 53 40Z" fill="'+c+'"/><path d="M38 23 49 40Q9 81 14 107Q20 134 65 134Q15 111 53 57L65 40Z" opacity=".13"/><path d="M84 49Q117 74 113 93" fill="none" stroke="white" stroke-linecap="round" stroke-width="10" opacity=".25"/><path d="M46 39Q69 45 93 39M70 43Q36 11 32 38T70 43Q98 19 106 38T70 43L49 65M70 43 92 66" fill="none" stroke="#ffcd49" stroke-width="6" stroke-linejoin="round" stroke-linecap="round"/><circle cx="70" cy="95" r="26" fill="#fff4d6"/><text x="70" y="106" text-anchor="middle" font-weight="bold" font-size="33" fill="#6c2930">'+value+'</text></svg>'
}
function chest(i){
 const t=m.turn,open=t.open===i||m.fase==='won';
 return '<svg viewBox="0 0 140 122" aria-hidden="true"><ellipse cx="70" cy="105" rx="64" ry="11" fill="#12274420"/><g transform="translate(0 '+(open?-22:0)+')"><path d="M14 64V50Q14 28 30 28h80q16 0 16 22v14Z" fill="#a85818" stroke="#733813" stroke-width="4"/><path d="M32 28v36m76-36v36" stroke="#ffbe2d" stroke-width="12"/></g>'+
 (open?'<g fill="#ffdc35" stroke="#c78412" stroke-width="3">'+range(12).map(j=>'<circle cx="'+(25+(j%6)*17)+'" cy="'+(51+(j>5?9:0)+Math.sin(j)*5)+'" r="10"/>').join('')+'</g>':'')+
 '<path d="M14 60h112v44H14Z" fill="#974815" stroke="#ffb721" stroke-width="7"/><path d="M32 59v47m76-47v47" stroke="#ffb721" stroke-width="10"/><rect x="52" y="55" width="36" height="39" rx="6" fill="#ffda46"/><text x="70" y="83" text-anchor="middle" font-weight="bold" font-size="25" fill="#6c3316">'+(open?t.hidden[i]:'?')+'</text></svg>'
}
function challenge(animate){
 const t=m.turn,won=m.fase==='won',g=m.g;
 let h='',sub='',html='';
 const choice=(act,i,inner,label,disabled=false,sel=false)=>'<button class="choice '+(sel?'wonpick':'')+'" data-action="'+act+'" data-i="'+i+'" '+(won||disabled?'disabled':'')+'>'+inner+'<b>'+label+'</b></button>';
 if(g===0){h='Escolha o lado do chute';sub='Gol vale '+m.gol+' pontos. Defesa vale '+m.defesa+'.';html=cenaPenalti(won?t.pick:null,won?t.hidden:null,animate)}
 if(g===1){
 h='Escolha um saco de presentes';sub='Os sacos escondem 0, 1, 2 e 3 pontos.';
 html='<div class="choices gifts">'+range(4).map(i=>choice('gift',i,sack(i),won?t.hidden[i]+' pts':'Saco '+(i+1),false,t.pick===i)).join('')+'</div>'
 }
 if(g===2||g===3)({h,sub,html}=velocidadeView(animate));
 if(g===7||g===8)({h,sub,html}=parView(animate));
 if(g===9||g===10)({h,sub,html}=duplaView(animate));
 if(g===4){
 h=t.open<0?'Escolha um baú':'Guardar ou trocar?';sub=t.open<0?'Os baús escondem 1, 2 e 4 moedas.':'Seu baú tem '+t.hidden[t.open]+(t.hidden[t.open]===1?' moeda':' moedas')+'. Guarde o valor ou toque em um dos outros baús. A troca é definitiva.';
 html='<div class="choices">'+range(3).map(i=>choice('chest',i,chest(i),won?t.hidden[i]+(t.hidden[i]===1?' moeda':' moedas'):t.open===i?'Seu baú':t.open<0?'Baú '+(i+1):'Trocar',t.open===i,t.pick===i)).join('')+'</div>'+(!won&&t.open>=0?btn('keep','Guardar moedas','ok','theme'):'')
 }
 if(g===5){
 h=t.reveal?'Memorize os animais':'Encontre um par';sub='O acerto já vale 1 ponto. Forme um par para ganhar mais 2.';
 html='<div class="choices animals">'+t.hidden.map((v,i)=>choice('pair',i,'<span class="jumbo">'+(t.picks.includes(i)||t.reveal||won?figuraAnimal(v,i):'?')+'</span>','Carta '+(i+1),t.reveal||t.picks.includes(i),t.picks.includes(i))).join('')+'</div>'+ (t.reveal?btn('flip','Virar as cartas','resume','theme'):'')
 }
 return '<section class="panel challenge cena-'+g+' '+(animate?'animada ':'')+(won?'resolved':'')+(animate&&g===0?' charging':'')+'"><div class="stagehead"><h2>'+(won?e(t.title):h)+'</h2><p>'+(won?e(m.names[t.team])+' · +'+m.logs[t.idx].pts+(m.logs[t.idx].pts===1?' ponto':' pontos'):sub)+'</p></div>'+html+(won?'<div class="row center">'+btn('continue',nextLabel(),'next','theme')+'</div>':'')+'</section>'
}
function resolve(pts,title,i=null){
 if(m.fase!=='bonus')return;
 Object.assign(m.turn,{pick:i,title});m.fase='won';record(pts,title);
 play(true,true);
 const now=m,t=m.turn,g=m.g;
 cenaSom(g,pts,t);
 const done=()=>{
   if(m!==now||m?.turn!==t||page!=='play'||paused||m.fase!=='won')return;
   const celebrar=g>=9?pts>1:g===0?t.pick!==t.hidden:g===5?pts===3:g===8?t.atingiu:pts>0;
   if(celebrar){if(![0,1,4,7,10].includes(g))sfx('chime',.76);celebrate()}
   else if(g!==9&&g!==10)sfx(pts>0?'tap':'wrong',.84)
 };
 const ms=[660,430,pts>0?1300:740,1550,440,245,0][g]??(g<=8?parDelay():duplaDelay());
 if(ms)setTimeout(done,ms);else done()
}
function bonusAction(a,i,el,ev){
 if(m?.fase!=='bonus'||paused)return;
 if(m.g===7||m.g===8)return parAction(a,i,el,ev);
 if(m.g===9||m.g===10)return duplaAction(a,i);
 const t=m.turn;
 if(a==='chutar'&&m.g===0){const f=i===t.hidden;resolve(f?m.defesa:m.gol,f?'O goleiro defendeu!':'Gooool!',i)}
 if(a==='gift'&&m.g===1)resolve(t.hidden[i],['Saco vazio! O acerto continua valendo.','Uma estrela de Natal!','Duas estrelas de Natal!','Três estrelas de Natal!'][t.hidden[i]],i);
 if(a==='turbo'&&m.g===2)resolve(t.hidden[i],t.hidden[i]?'Turbo ativado!':'Obstáculo na pista!',i);
 if(a==='safe'&&[2,3].includes(m.g)){t.pos=32;resolve(m.g===2?1:2,m.g===2?'Avanço seguro!':'Abastecimento seguro!')}
 if(a==='fuel'&&m.g===3){
 let box=$('needle').parentElement.getBoundingClientRect(),pin=$('needle').getBoundingClientRect();
 t.pos=Math.max(0,Math.min(100,(pin.x+pin.width/2-box.x)*100/box.width));const dist=Math.abs(t.pos-50);
 resolve(dist<=10?3:dist<=30?2:1,dist<=10?'Na mosca!':'Decolagem autorizada!')
 }
 if(a==='chest'&&m.g===4&&t.open!==i){
 if(t.open<0){t.open=i;sfx('coin');play(false)}else resolve(t.hidden[i],'Tesouro trocado!',i)
 }
 if(a==='keep'&&m.g===4&&t.open>=0)resolve(t.hidden[t.open],'Tesouro guardado!',t.open);
 if(a==='flip'&&m.g===5){t.reveal=false;sfx('flip');play(false)}
 if(a==='pair'&&m.g===5&&!t.reveal&&!t.picks.includes(i)){
 t.picks.push(i);
 if(t.picks.length===1){sfx('flip');play(false)}else{const pair=t.hidden[t.picks[0]]===t.hidden[i];resolve(pair?3:1,pair?'Par encontrado!':'Animais diferentes. Você manteve o ponto!')}
 }
}
function celebrate(){
 if(matchMedia('(prefers-reduced-motion: reduce)').matches)return;
 const wrap=document.createElement('div');wrap.className='confetti';wrap.setAttribute('aria-hidden','true');
 wrap.innerHTML=range(50).map(i=>'<i style="left:'+rnd(100)+'%;animation-delay:'+rnd(480)+'ms;background:'+[...colors,'#ffd827'][rnd(9)]+'"></i>').join('');root.append(wrap);setTimeout(()=>wrap.remove(),2300)
}
