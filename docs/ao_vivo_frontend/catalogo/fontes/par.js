// Roleta do Saber e Tiro ao Alvo. O resultado é registrado na jogada,
// inclusive se a partida for interrompida no meio da animação.
const parSetores = [5,2,3,1,4,2,3,1,4,2,3,1];
const parCores = [
 ['#fff58a','#ffb000'],['#fe65a4','#d91074'],['#46ccff','#076bdc'],
 ['#b781ff','#6f30dc'],['#44f9ae','#008e80'],['#ff9865','#f14a2d']
];
const parAnimar = ()=> !matchMedia('(prefers-reduced-motion: reduce)').matches;
const parDuracao = 2800;
function parStart(){
 if(m.g===7){
  m.turn.hidden=rnd(parSetores.length);
  m.turn.graus=0;
 }
}
function parDelay(){
 if(!parAnimar())return 0;
 return m.g===7?parDuracao+70:m.g===8?480:0
}
function parBrilho(){
 return '<svg class="par-brilho" viewBox="0 0 1040 440" preserveAspectRatio="xMidYMid slice" aria-hidden="true">'+
 '<defs><path id="par-star" d="M0-17Q2-1 13 0Q2 1 0 17Q-2 1-13 0Q-2-1 0-17Z"/></defs>'+
 '<g fill="#cdbdff" opacity=".25">'+range(100).map(i=>'<circle cx="'+((i*226)%1040)+'" cy="'+((i*i*107)%440)+'" r="'+(i%3+.6)+'"/>').join('')+'</g>'+
 range(28).map(i=>'<g transform="translate('+((i*251+73)%990+20)+' '+((i*67+21)%409+14)+') scale('+(i%5/4+.3)+')"><use href="#par-star" class="par-estrela" fill="'+['#ffe579','#ffeefe','#85f8ff'][i%3]+'" style="animation-delay:-'+i/7+'s"/></g>').join('')+
 range(32).map(i=>'<rect x="-4" y="-12" width="8" height="22" rx="3" transform="translate('+((i*367+112)%1050)+' '+((i*i*29+8)%442)+') rotate('+(i*36)+')" fill="'+['#00f4ff','#ff4e99','#ffd03e','#ce95ff'][i%4]+'"/>').join('')+'</svg>'
}
function parDisco(t){
 const fim=m.fase==='won', graPos=t.graus||0;
 const star='M0-13L4-4 14-3 6 3 8 13 0 8-8 13-6 3-14-3-4-4Z';
 const defs='<defs>'+
 parCores.map((c,i)=>'<linearGradient id="parCor'+i+'" x1="0" y1="0" x2="0" y2="1"><stop stop-color="'+c[0]+'"/><stop offset=".86" stop-color="'+c[1]+'"/><stop offset="1" stop-color="#2e1374"/></linearGradient>').join('')+
 '<linearGradient id="parOuro" x2=".25" y2="1"><stop stop-color="#fff78c"/><stop offset=".22" stop-color="#ffbd1c"/><stop offset=".55" stop-color="#ff8d0d"/><stop offset=".8" stop-color="#ffbc1d"/><stop offset="1" stop-color="#fff4a0"/></linearGradient>'+
 '<linearGradient id="parBotao" x2=".1" y2="1"><stop stop-color="#fff693"/><stop offset=".55" stop-color="#ffcd27"/><stop offset="1" stop-color="#ffac0d"/></linearGradient>'+
 '<radialGradient id="parLuz"><stop stop-color="#fff"/><stop offset=".48" stop-color="#fffbc4"/><stop offset=".63" stop-color="#ffe45e"/><stop offset="1" stop-color="#ff7a00" stop-opacity="0"/></radialGradient>'+
 '<path id="parDecor" d="'+star+'"/></defs>';
 const setores=parSetores.map((p,i)=>{
  const k=i%6, top=i===0;
  const setor='<path d="M0 0L-49.7-185.46A192 192 0 0 1 49.7-185.46Z" fill="url(#parCor'+k+')" stroke="#ffffff88" stroke-width="2"/>';
  const marcas='<use href="#parDecor" transform="translate(0 -92) scale(.72)" fill="'+(top?'#fff':'#fff9ea')+'" opacity=".75"/>';
  return '<g transform="rotate('+(30*i)+')">'+setor+marcas+'<text text-anchor="middle" y="-117" font-family="Nunito,Arial,sans-serif" font-weight="800" font-size="58" stroke-width="5" fill="'+(top?'#54218b':'#fff')+'" stroke="'+(top?'#fff3a8':'#39227988')+'" paint-order="stroke" stroke-linejoin="round">'+p+'</text><circle r="3.6" cy="-173" fill="white" opacity=".65"/></g>'
 }).join('');
 const parafuso=range(12).map(i=>'<g transform="rotate('+(15+30*i)+')"><circle cy="-181" r="7.5" fill="#592071"/><circle cy="-182" r="6.5" fill="url(#parOuro)"/><circle cy="-185" r="2" fill="white"/></g>').join('');
 const luzes=range(36).map(i=>'<g transform="rotate('+(10*i)+')"><circle class="par-luz" cy="-207" r="15" fill="url(#parLuz)" style="animation-delay:-'+(i%3*240)+'ms"/></g>').join('');
 const disco='<g class="par-disco" style="--par-final:'+graPos+'deg;--par-tempo:'+parDuracao+'ms">'+setores+parafuso+'</g>';
 const botao='<g class="par-hub"><circle cy="4" r="70" fill="#34005a" opacity=".55"/><circle r="67" fill="url(#parOuro)" stroke="#54216a" stroke-width="3"/><circle r="60" fill="#803205"/><circle cy="-3" r="58" fill="url(#parBotao)" stroke="#fffbcf" stroke-width="2"/>'+
 '<g class="par-botao-texto" fill="#4c177c"><path d="M18-22a20 20 0 1 1-3-13M18-46l1 14-13 1" fill="none" stroke="#581877" stroke-width="6" stroke-linejoin="round" stroke-linecap="round" transform="scale(.75) translate(0 -7)"/><text y="26" text-anchor="middle" font-size="30" font-weight="800" stroke="#4c177c" stroke-width="1">GIRAR</text></g>'+
 (fim?'<g class="par-placar-centro" fill="#50156d"><text y="7" font-size="54" text-anchor="middle" font-weight="800">+'+parSetores[t.pick]+'</text><text y="31" text-anchor="middle" font-size="17" font-weight="800">'+(parSetores[t.pick]===1?'PONTO':'PONTOS')+'</text></g>':'')+'</g>';
 const ponteiro='<g class="par-pino"><path fill="#35073366" d="M-31-212Q-32-231 0-231Q32-231 31-212L0-152Z"/><path stroke="#8c380d" stroke-width="4" stroke-linejoin="round" fill="url(#parOuro)" d="M-32-218Q-34-241 0-241Q34-241 32-218L0-159Z"/><path fill="#e62158" d="M-21-217Q-20-230 0-230Q20-230 21-217L0-179Z"/><circle r="10" cy="-216" fill="#ff9cd5"/><circle cx="-2" cy="-218" r="5" fill="white"/></g>';
 return '<button type="button" data-action="roleta" data-i="0" class="par-girar" aria-label="Girar a roleta de pontos" '+(fim?'disabled':'')+'><svg viewBox="-240 -250 480 490" aria-hidden="true">'+defs+
 '<circle cy="6" r="228" fill="#310758"/><circle cy="3" r="224" fill="#c9530d"/><circle r="222" fill="url(#parOuro)" stroke="#fff6ac" stroke-width="2"/><circle r="215" fill="#8f3818"/><circle r="212" fill="#c05811"/><circle r="196" fill="#242071" stroke="#fff798" stroke-width="4"/>'+luzes+disco+botao+ponteiro+'</svg></button>'
}
function parMontanha(){
 const arvore='<path d="M0-58V1" fill="none" stroke="#2c3c54" stroke-width="9"/><path d="M0-122L-19-76H-11L-30-45H-20L-39-15Q0 2 39-15L20-45H30L11-76H19Z" fill="#097675"/><path d="M0-122L-19-76H-11L-30-45H-20L-39-15L0-9Z" fill="#36ad82"/>';
 return '<svg class="par-fundo" viewBox="0 0 1000 420" preserveAspectRatio="xMidYMax slice" aria-hidden="true"><defs><linearGradient id="parCeu" x2="0" y2="1"><stop stop-color="#3c7ffa"/><stop offset=".55" stop-color="#6cccfb"/><stop offset="1" stop-color="#fffcc9"/></linearGradient><g id="parPinho">'+arvore+'</g><path id="parNuvem" fill="#f9feff" d="M-130 0Q-121-19-90-21Q-83-75-31-55Q-7-135 47-57Q91-65 103-20Q134-26 154 0Z"/></defs>'+
 '<path d="M0 0H1000V420H0Z" fill="url(#parCeu)"/><circle cx="780" cy="114" r="85" fill="#fff3ab" opacity=".25"/><circle cx="780" cy="114" r="61" fill="#fff7b3"/>'+
 '<g opacity=".8"><use href="#parNuvem" transform="translate(146 131) scale(.85)"/><use href="#parNuvem" transform="translate(925 170) scale(1.2)"/><use href="#parNuvem" transform="translate(498 170) scale(.62)"/></g>'+
 '<path d="M0 230L88 122L198 223L363 62L514 222L677 120L811 246L967 83L1000 141V340H0Z" fill="#568dcf"/><path d="M198 223L363 62L318 221L389 235L331 288L177 271ZM811 246L967 83L913 261L839 313Z" fill="#3976bd"/>'+
 '<path fill="#f7fffd" d="M306 118L363 62L430 133L382 113L367 148L348 107L303 139ZM617 158L677 120L724 166L681 150L673 171L650 148ZM904 149L967 83L1000 141L976 124L950 158L944 132Z"/>'+
 '<path d="M0 247Q170 186 392 245T814 241L1000 208V335H0" fill="#428c91"/><path d="M0 270Q188 214 370 272Q622 184 1000 289V329H0Z" fill="#8eda4b"/><path d="M0 306Q175 240 522 292Q704 252 1000 273V362H0Z" fill="#55bd51"/>'+
 range(28).map(i=>'<use href="#parPinho" transform="translate('+(i*38)+' '+(284+(i*17%28))+') scale('+(i%5*.092+.36)+')"/>').join('')+
 '<path d="M0 304Q250 265 490 318Q731 252 1000 317V420H0Z" fill="#a5dc3f"/><path d="M0 330Q550 283 1000 377V420H0Z" fill="#75c941"/><path d="M0 402L1000 333V420H0Z" fill="#54b844"/>'+
 '<use href="#parPinho" transform="translate(0 357) scale(2)"/><use href="#parPinho" transform="translate(75 351) scale(1.35)"/><use href="#parPinho" transform="translate(997 345) scale(1.8)"/><use href="#parPinho" transform="translate(910 349) scale(1.3)"/>'+
 range(45).map(i=>'<path d="M'+((i*147)%1000)+' '+(357+i*137%66)+'l7 -11 -1 8 10 -6 -6 9Z" fill="#367c38" opacity=".28"/>').join('')+'</svg>'
}
function parBandeiras(){
 return '<svg class="par-bandeiras" viewBox="0 0 1000 80" preserveAspectRatio="none" aria-hidden="true"><path d="M-20 2Q188 73 500 6Q768 75 1020 0" fill="none" stroke="#453659" stroke-width="5"/>'+
 range(20).map(i=>{let j=i%10+.5;return '<g transform="translate('+(i*50+24)+' '+(7+1.38*j*(10-j))+') rotate('+((5-j)*3)+')"><path d="M-18-2H18L0 35Z" fill="#225685" opacity=".35" transform="translate(2 3)"/><path d="M-18-2H18L0 35Z" fill="'+['#ffd431','#ff485d','#f5ffff','#45dfbb'][i%4]+'"/><path d="M-18-2H0V35Z" fill="white" opacity=".18"/></g>'}).join('')+'</svg>'
}
function parMira(t){
 const fim=m.fase==='won';
 const cores=['#34477f','#ffffff','#2bc5ff','#e9355d','#ffd849'];
 const base='<div class="par-rail"></div><div class="par-alvo" style="--par-cx:'+(fim?t.alvoX:50)+'%"><div class="par-poste"></div><svg class="par-circulos" viewBox="-160 -160 320 320" aria-hidden="true">'+
 '<circle r="158" fill="#152547"/><circle r="154" fill="#ffc56e"/><circle r="151" fill="#754234"/>'+
 cores.map((c,i)=>'<circle r="'+(148-29*i)+'" fill="'+c+'" stroke="#132a4c" stroke-width="1.4"/>').join('')+
 '<path d="M0-25 7-8 26-7 12 5 16 22 0 13-16 22-12 5-26-7-7-8Z" fill="#fff9c0" stroke="#e88608" stroke-width="2"/>'+
 range(2).map(j=>range(4).map(i=>'<text x="'+((134-i*29)*(j?1:-1))+'" y="7" font-size="19" font-weight="bold" text-anchor="middle" fill="'+(i===1||i===2?'#131e42':'#ffffff')+'">'+(i+1)+'</text>').join('')).join('')+
 '<text y="8" text-anchor="middle" font-size="22" font-weight="bold" fill="#7a3a02">5</text><path d="M-102-96A141 141 0 0 1 104-95" fill="none" stroke="#fff" opacity=".31" stroke-width="7" stroke-linecap="round"/></svg></div>';
 const mira='<svg class="par-reticulo" viewBox="0 0 100 100" aria-hidden="true"><g fill="none" stroke-linejoin="round" stroke-linecap="round"><path id="parMira" d="M40 15A37 37 0 0 0 15 40M60 15A37 37 0 0 1 85 40M85 60A37 37 0 0 1 60 85M40 85A37 37 0 0 1 15 60M50 3V24M50 76V97M3 50H24M76 50H97"/><use href="#parMira" stroke="#0c153b" stroke-width="9"/><use href="#parMira" stroke="#fff" stroke-width="5"/></g><circle cx="50" cy="50" r="3.5" fill="#131332" stroke="white" stroke-width="2"/></svg>';
 let impacto='';
 if(fim){
  const x=t.tiroX,y=t.tiroY;
  const ponto=t.atingiu?[t.noAlvoX,t.noAlvoY]:[x,y];
  impacto='<span class="par-impacto" style="left:'+ponto[0]+'%;top:'+ponto[1]+'%;--par-x:'+(50-x)+'cqw;--par-y:'+(110-y)+'cqh;--par-r:'+(x>55?-1:1)+'"><i class="par-onda"></i>'+
  range(12).map(k=>'<i class="par-raio" style="--par-grau:'+(30*k)+'deg;--par-c:'+['#fff','#fff477','#ffb623'][k%3]+'"></i>').join('')+
  '<svg viewBox="-15 -15 120 120" aria-hidden="true"><circle cx="4" cy="8" r="13" fill="#06071b66"/><circle r="13" fill="#fff" stroke="#1e214d" stroke-width="4"/><path d="M0 0L57 57" stroke="#222156" stroke-width="16" stroke-linecap="round"/><path d="M0 0L57 57" stroke="#66f5ff" stroke-width="9" stroke-linecap="round"/><path d="M32 32L71 42L95 72L67 67L72 95L42 73Z" stroke="#25184c" stroke-width="4" stroke-linejoin="round" fill="#ff3764"/><path d="M33 33L66 66L91 70L69 44Z" fill="#ff8a5b"/><path d="M46 71L62 79L58 65L40 48Z" fill="#c30967"/></svg></span>'
  if(t.atingiu)impacto='<span class="par-local" style="--par-cx:'+t.alvoX+'%">'+impacto+'</span>';
 }
 return '<button class="par-campo '+(t.atingiu?'par-acerto':'')+'" type="button" data-action="alvo" data-i="0" aria-label="Toque no alvo ou pressione Enter para lançar no centro da mira." '+(fim?'disabled':'')+'>'+parMontanha()+parBandeiras()+base+(fim?impacto:mira)+'</button>'
}
function parView(animate){
 const r=m.g===7,t=m.turn,fim=m.fase==='won',run=fim&&animate&&parAnimar();
 const h=r?'Gire a roleta':'Mire no centro do alvo';
 const sub=r?'Toque em GIRAR e veja onde o ponteiro vai parar. Cada faixa vale de 1 a 5 pontos.':'Toque no alvo ou lance quando ele passar pela mira. O centro vale 5 pontos!';
 let html='<div class="par-jogo '+(r?'par-roleta':'par-tiro')+(run?' par-animar':'')+(fim?' par-fim':'')+'">';
 html+=r?parBrilho()+parDisco(t):parMira(t);
 html+='</div>';
 if(!r&&!fim)html+='<div class="row center par-controles"><button type="button" class="btn theme" data-action="alvo-centro" data-i="0">'+ic('star')+'Lançar na mira</button></div>';
 return {h,sub,html}
}
function parAction(a,i,el,ev){
 if(m?.fase!=='bonus'||paused)return;
 const t=m.turn;
 if(m.g===7&&a==='roleta'){
  const k=t.hidden;
  // O setor k fica a 30*k graus do topo. O giro termina exatamente no seu centro.
  t.graus=1440-30*k;
  if(parAnimar()){
   sfx('spin',.57);
   // Cruzamentos da lingueta, sincronizados com 1-(1-t)^3 da transição CSS.
   for(let ang=15;ang<t.graus;ang+=30){
    const tempo=1-Math.cbrt(1-ang/t.graus);
    sfx('tick',.25+tempo*.40,1.26-.44*tempo,tempo*parDuracao/1000)
   }
   sfx('chime',.7,1.15,parDuracao/1000)
  }
  const pts=parSetores[k];
  resolve(pts,pts===5?'Prêmio máximo!':pts===1?'A roleta marcou 1 ponto!':'A roleta marcou '+pts+' pontos!',k);
 }
 if(m.g===8&&(a==='alvo'||a==='alvo-centro')){
  const campo=document.querySelector('.par-campo');
  if(!campo)return;
  const box=campo.getBoundingClientRect(),alvo=campo.querySelector('.par-alvo').getBoundingClientRect();
  if(!box.width||!box.height||!alvo.width)return;
  const mira=a==='alvo-centro'||!ev||(!ev.detail&&!ev.pointerType)||!Number.isFinite(ev.clientX);
  const x=mira?box.width/2:Math.max(0,Math.min(box.width,ev.clientX-box.left));
  const y=mira?box.height/2:Math.max(0,Math.min(box.height,ev.clientY-box.top));
  const cx=alvo.left-box.left+alvo.width/2,cy=alvo.top-box.top+alvo.height/2;
  const r=Math.hypot(x-cx,y-cy)*320/alvo.width;
  const pts=r<=32?5:r<=61?4:r<=90?3:r<=119?2:1;
  // Registra o ponto em relação ao círculo para conservar a posição ao mudar a orientação da tela.
  t.noAlvoX=50+(x-cx)/alvo.width*100;t.noAlvoY=50+(y-cy)/alvo.height*100;
  t.atingiu=r<=148;t.alvoX=cx/box.width*100;t.tiroX=x/box.width*100;t.tiroY=y/box.height*100;
  sfx('shot',.9);sfx('impact',r>148?.44:.8,r>148?.7:1.04,parAnimar()?.3:.08);
  resolve(pts,r>148?'Fora do alvo. O acerto vale 1 ponto!':pts===5?'Na mosca!':pts===1?'Anel externo!':'Acertou o alvo!',pts)
 }
}
