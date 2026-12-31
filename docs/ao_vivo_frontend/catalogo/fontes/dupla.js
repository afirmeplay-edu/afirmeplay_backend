// Batalha Naval e Campo Minado. Os mapas são comuns às equipes de uma partida.
const dpCoord=i=>'ABCDE'[Math.floor(i/5)]+(1+i%5);
const dpVizinhos=i=>range(25).filter(j=>j!==i&&Math.abs(i%5-j%5)<=1&&Math.abs(Math.floor(i/5)-Math.floor(j/5))<=1);
const dpTerminou=d=>d.frota?d.frota.every(n=>n.every(i=>d.feitas.includes(i))):d.minas.every(i=>d.feitas.includes(i))||d.feitas.filter(i=>!d.minas.includes(i)).length===25-d.minas.length;
function duplaStart(){
 if(m.g!==9&&m.g!==10)return;
 if(m.dupla&&!dpTerminou(m.dupla))return;
 const d=m.dupla={mapa:(m.dupla?.mapa||0)+1,feitas:[]};
 if(m.g===9){
   d.frota=[];
   // Em qualquer passo resta espaço para o barco seguinte em alguma linha ou coluna.
   for(const tam of [4,3,2]){
     const opcoes=[];
     for(const i of range(25))for(const passo of [1,5]){
       if((passo===1?i%5:Math.floor(i/5))+tam>5)continue;
       const navio=range(tam).map(k=>i+passo*k);
       if(!d.frota.some(n=>n.some(p=>navio.includes(p))))opcoes.push(navio);
     }
     d.frota.push(opcoes[rnd(opcoes.length)]);
   }
 }else{
   const fora=shuffle(range(25).filter(i=>i!==12&&!dpVizinhos(12).includes(i)));
   const perto=shuffle(dpVizinhos(12)),n=rnd(3);
   d.minas=perto.slice(0,n).concat(fora.slice(0,5-n));
   d.feitas.push(12);
 }
}
function duplaDelay(){return m.g===9?870:710}
function duplaAction(a,i){
 const mar=m.g===9,d=m.dupla,t=m.turn;
 if(![9,10].includes(m.g)||a!==(mar?'navDisparo':'minaAbrir')||m.fase!=='bonus'||!d||!Number.isInteger(i)||i<0||i>=25||d.feitas.includes(i))return;
 const coord=dpCoord(i);
 d.feitas.push(i);
 const barco=mar&&d.frota.find(n=>n.includes(i));
 const afundou=!!barco&&barco.every(j=>d.feitas.includes(j));
 const perigo=!mar&&d.minas.includes(i);
 const pts=mar?(barco?(afundou?5:3):1):(perigo?1:3);
 const resultado=mar?(barco?(afundou?'Navio afundado!':'Navio atingido!'):'Água! Vale o acerto.'):(perigo?'Uma mina! Vale o acerto.':'Terreno seguro!');
 t.dpEfeito=mar?(barco?'explosion':'splash'):(perigo?'explosion':'chime');
 sfx(mar?'shot':'dig');
 resolve(pts,coord+' · '+resultado,i);
 // O relógio do áudio mantém o intervalo mesmo durante a animação.
 sfx(t.dpEfeito,1,1,mar ? .245 : .17);
}
function dpArteMar(){
 return `<svg class="dp-vista" aria-hidden="true" viewBox="0 0 500 290" xmlns="http://www.w3.org/2000/svg">
 <defs>
 <linearGradient id="dpCeo" x2="0" y2="1"><stop stop-color="#0c7dce"/><stop offset=".65" stop-color="#78ebf9"/><stop offset="1" stop-color="#fff6b7"/></linearGradient>
 <linearGradient id="dpOnda" x2="0" y2="1"><stop stop-color="#02c8df"/><stop offset=".6" stop-color="#007bce"/><stop offset="1" stop-color="#034580"/></linearGradient>
 <linearGradient id="dpCasco" x2="0.35" y2="1"><stop stop-color="#5486c0"/><stop offset=".4" stop-color="#23548f"/><stop offset="1" stop-color="#0a214d"/></linearGradient>
 <linearGradient id="dpMetal" x2="0" y2="1"><stop stop-color="#fff"/><stop offset=".6" stop-color="#b5e0ef"/><stop offset="1" stop-color="#789ab5"/></linearGradient>
 <g id="dpPalma"><path d="M0 39 Q-2 20 9 3" stroke="#9b562e" stroke-width="6" fill="none"/><path d="M9 6Q-12 4 -19 19Q-20 3 -3 0Q-16 -1 -20 2Q-14 -10 2 -6Q-9 -14 -8 -21Q7 -18 10 -6Q26 -19 36 -5Q22 -9 18 0Q41 -5 40 16Q23 2 15 6Q28 10 19 26Q17 14 9 6" fill="#119956"/><path d="M-10 6Q1 0 12 2Q23 -7 31 -6Q17 -10 10 0Q-5 -7 -10 6" fill="#b3e648"/></g>
 <g id="dpNuvem"><path d="M0 10q5 -15 19 -10a17 17 0 0 1 33 -3q20 -8 25 8q15 -4 20 7h-96z" fill="#fff"/></g>
 <g id="dpEspuma"><path d="M0 5 Q12 11 23 2 Q38 8 44 1" fill="none" stroke="#9beefc" stroke-width="3" stroke-linecap="round"/></g></defs>
 <rect width="500" height="202" fill="url(#dpCeo)"/>
 <circle cx="401" cy="66" r="59" opacity=".17" fill="#fffcbd"/><circle cx="401" cy="66" r="38" fill="#fff2ae"/>
 <g class="dp-nuvens"><use href="#dpNuvem" transform="translate(-24 55) scale(1.65)" opacity=".7"/><use href="#dpNuvem" transform="translate(317 99) scale(1.25)" opacity=".8"/><use href="#dpNuvem" x="60" y="123" opacity=".55"/></g>
 <path d="M-20 195 L25 157 40 167 70 143 102 169 128 146 199 186 305 191 360 171 389 175 434 143 476 165 520 134 520 214H-20Z" fill="#3ebfc0"/>
 <rect y="191" width="500" height="99" fill="url(#dpOnda)"/>
 <path d="M380 194Q455 150 510 178V194Z" fill="#ffe085"/><use href="#dpPalma" transform="translate(460 140) scale(1.02)"/><use href="#dpPalma" transform="translate(445 148) scale(-.8 .8)"/>
 <path d="M408 180Q415 164 426 172Q442 151 457 170Q468 151 484 162Q490 141 514 150L510 186Q453 173 408 180" fill="#238b61"/>
 <path d="M278 46q10 -1 15 5q3 -9 16 -8M308 60q5 -1 9 4q2 -6 9 -6" fill="none" stroke="#154579" stroke-linecap="round" stroke-width="3"/>
 ${range(9).map(i=>'<use href="#dpEspuma" x="'+((71*i+20)%475)+'" y="'+(196+i%3*18)+'"/>').join('')}
 <g class="dp-embalando"><g class="dp-navio" stroke="#102954" stroke-width="4" stroke-linecap="round" stroke-linejoin="round">
 <path d="M158 149V66m-15 21h30m26 18V24m-21 37h42m-33 -15h24m21 42V54" fill="none"/>
 <path d="M199 24c-17 -9 -35 10 -53 0l3 24c15 8 35 -9 50 0z" fill="#ff593e" stroke-width="2"/><path d="m169 32 3 3 5 -2 -1 5 4 3 -6 1 -2 5 -3 -4 -4 1 2 -6 -4 -3 5 1" transform="translate(0 -5)" fill="#ffe78a" stroke="none"/>
 <path d="m126 128 -10 -36h26l14 35m-65 24 -15 -40h28l18 34" fill="#ef6f31"/>
 <path d="m116 92 -3 -9h28l3 9zm-40 19 -4 -8h30l3 8" fill="#466286"/>
 <path d="M89 170l-4 -37 67 -2 14 -28h78l22 52 36 -2 16 25Z" fill="url(#dpMetal)"/>
 <path d="M165 132v-30l-6 -16 91 -4 -7 22v29" fill="url(#dpMetal)"/><path d="M154 88l3 -10h86l10 6z" fill="#3369a0"/>
 <path d="M159 95h88l-5 13h-78z" fill="#143f63" stroke="none"/>
 ${range(5).map(i=>'<path d="M'+(165+16*i)+' 96h10v8h-8z" fill="#39e6ff" stroke="none"/>').join('')}
 <path d="M175 139v-16h23v17m11 0v-18h25v18" fill="#6e9ac2"/>
 <path d="M69 174v-25l130 -7 33 7 31 -1 5 18" fill="url(#dpMetal)"/>
 <g class="dp-canhao"><path d="M302 138l81 -28 7 15 -83 32" fill="#7e9ab8"/><path d="m380 109 12 -5 8 20 -13 5z" fill="#2d4765"/>
 <path d="m270 168 6 -30 26 -9 25 10 9 28" fill="url(#dpMetal)"/><path d="M319 142l10 22H313v-25" fill="#688bad" stroke="none"/><circle cx="298" cy="146" r="6" fill="#395371"/>
 </g>
 <path d="M45 160l133 3q167 3 265 -26l-35 65 -46 23H99l-36 -25z" fill="url(#dpCasco)"/>
 <path d="M51 165q249 14 383 -21l-5 10q-113 34 -373 20z" fill="#b7e5fc" stroke="none"/>
 <path d="M70 203q211 15 341 -7l-15 19 -25 15 -274 1z" fill="#ff563c"/><path d="M413 144l-20 58 -32 21 22 -34 7 -38Z" fill="#15365e" stroke="none"/>
 ${range(5).map(i=>'<circle cx="'+(94+i*42)+'" cy="190" r="7" fill="#88e4fa" stroke-width="3"/>').join('')}
 <path d="m342 164 6 9 11 -1 -8 8 3 10 -11 -5 -9 5 2 -11 -8 -7 11 1z" fill="#ffd853" stroke="none"/>
 <path d="M386 115l40 -26 -8 20 29 6 -30 7 5 18z" class="dp-fogo" fill="#ffdc40" stroke="#fff5c4" stroke-width="4"/>
 </g></g>
 <g class="dp-ondas">
 <path d="M-25 228q16 -8 45 -2q45 -19 82 -1q35 -7 70 4q159 -22 207 -12q24 -37 52 -20q-14 2 -11 12q30 -18 49 0q-13 -1 -16 8q22 -7 70 -5v80H-25Z" fill="url(#dpOnda)"/>
 <path d="M-10 218Q34 204 70 222Q102 214 131 232Q198 208 268 227Q308 208 358 220Q374 200 395 206Q414 171 446 190Q411 188 415 211Q437 192 463 206Q444 202 441 218Q472 210 509 216Q439 224 413 239Q414 210 382 226Q351 237 311 226Q254 253 199 230Q134 254 87 232Q29 232 -10 218" fill="#ecffff"/>
 <path d="M5 240Q58 231 92 250Q135 252 168 242M230 251Q279 241 330 245M358 253Q394 233 451 241" fill="none" stroke="#45e4fc" stroke-width="5" stroke-linecap="round"/>
 ${range(9).map(i=>'<circle cx="'+(397+53*Math.sin(i*2.9))+'" cy="'+(198+22*Math.cos(i*1.7))+'" r="'+(2+i%3)+'" fill="#fff"/>').join('')}
 </g></svg>`
}
function dpArteMina(){
 return `<svg class="dp-vista" aria-hidden="true" viewBox="0 0 500 290" xmlns="http://www.w3.org/2000/svg">
 <defs>
 <linearGradient id="dpFundo" x2=".15" y2="1"><stop stop-color="#21b9d3"/><stop offset=".55" stop-color="#fff6b9"/><stop offset="1" stop-color="#c0d84f"/></linearGradient>
 <linearGradient id="dpOuro" x2=".05" y2="1"><stop stop-color="#ffe780"/><stop offset=".55" stop-color="#ffba26"/><stop offset="1" stop-color="#e2710d"/></linearGradient>
 <linearGradient id="dpLata" x2="0" y2="1"><stop stop-color="#75adc9"/><stop offset=".45" stop-color="#476585"/><stop offset="1" stop-color="#19293e"/></linearGradient>
 <linearGradient id="dpChao" x2=".04" y2="1"><stop stop-color="#d0ec53"/><stop offset=".4" stop-color="#47b057"/><stop offset="1" stop-color="#09604d"/></linearGradient>
 <g id="dpRoda" stroke="#142239" stroke-width="5"><circle r="43" fill="#243451"/><circle r="33" fill="url(#dpLata)"/><circle r="24" fill="#152543"/><circle r="11" fill="url(#dpOuro)"/><path stroke="#85b4ce" stroke-width="3" d="M-35 1Q-32 -30 -4 -35"/></g>
 <g id="dpDiamante" stroke-linejoin="round" stroke="#05665e" stroke-width="2.5"><path d="M0 -64l18 24v33L3 13 -15 2 -24 -38z" fill="#21e0ac"/><path d="M-1 -61l-5 32 -16 -9z" fill="#d8ffed" stroke="none"/><path d="M-5 -30l22 -10v31L3 11z" fill="#05a096" stroke="none"/><path d="M-18 -34l12 4 20 -8M-6 -30l8 33" fill="none" stroke="#a6ffde"/></g>
 <g id="dpFaísca"><path d="M0 -14Q1 -2 11 0Q2 1 0 14Q-1 2 -11 0Q-1 -1 0 -14" fill="#fff8bc"/></g>
 <g id="dpPinho"><path d="M-6 0l3 -70h5L7 0" fill="#6b441e"/><path d="M0 -105l22 43 -10 -2 18 25 -12 -2 19 26 -37 -7 -35 5 17 -24 -10 1 18 -26 -10 2z" fill="#167149"/><path d="M0 -105l-4 43 4 -8 -8 33 6 -8 -7 23 -26 5 17 -24 -10 1 18 -26 -10 2z" fill="#41ab42"/></g></defs>
 <rect width="500" height="290" fill="url(#dpFundo)"/>
 <circle cx="108" cy="62" r="53" fill="#fffac4" opacity=".5"/><circle cx="108" cy="62" r="32" fill="#fffce0"/>
 <path fill="#60c2ac" d="M0 99L53 132 94 86 128 131 183 40 240 110 291 55 342 86 418 39 521 91V193H0Z"/>
 <path fill="#f8ffeb" d="M157 83L183 40 215 80 192 68 184 80 176 66ZM388 58L418 39 462 61 431 58 418 67 411 54Z"/>
 <path d="M0 176Q91 103 228 170Q379 81 510 131V265H0Z" fill="#59ac59"/>
 <use href="#dpPinho" transform="translate(20 196) scale(1.65)"/><use href="#dpPinho" transform="translate(85 175) scale(.8)"/><use href="#dpPinho" transform="translate(375 175) scale(.77)"/><use href="#dpPinho" transform="translate(413 179) scale(1.25)"/><use href="#dpPinho" transform="translate(475 173) scale(1.81)"/>
 <path fill="url(#dpChao)" d="M0 150Q112 196 262 174Q462 140 500 160V301H0Z"/>
 <path d="M0 205Q121 170 245 194Q438 175 504 208V258L0 263Z" fill="#e8b549"/>
 <ellipse cx="257" cy="237" rx="190" ry="16" fill="#784220" opacity=".5"/>
 <g class="dp-trem" stroke-linejoin="round" stroke-linecap="round">
 <path d="M-12 214H519V227H-12Z" fill="#755238"/><path d="M-12 213L519 209V215L-12 218Z" fill="#fdebb0"/>
 ${range(9).map(i=>'<path d="M'+(-32+i*67)+' 229l24 28h45l-29 -28z" fill="#8c5425" stroke="#582b1b" stroke-width="4"/>').join('')}
 <rect x="-6" y="234" width="520" height="12" rx="5" fill="#3b4252"/><path d="M-5 235H510" stroke="#c5d0d7" stroke-width="6"/>
 <g class="dp-vagao" stroke="#273042" stroke-width="5">
 <path d="M121 106l34 95 196 5 30 -106z" fill="#2e3f60"/>
 <path d="M119 109l-7 -35 260 9 -7 33z" fill="#80533e"/>
 <g transform="translate(268 54)"><use href="#dpDiamante" transform="translate(-83 46) rotate(-24)"/><use href="#dpDiamante" transform="translate(-33 33) rotate(-12) scale(1.12)"/><use href="#dpDiamante" transform="translate(37 44) rotate(29) scale(1.3)"/><use href="#dpDiamante" transform="translate(-4 48) rotate(8)"/><use href="#dpDiamante" transform="translate(62 54) rotate(29) scale(.86)"/><use href="#dpDiamante" transform="translate(-54 65) rotate(-36) scale(1.13)"/></g>
 <path d="M103 95L383 92 344 197H143Z" fill="url(#dpOuro)"/>
 <path d="M320 102h60l-36 95h-44" fill="#994e2d"/>
 <path d="M126 108L156 187H288L303 107" fill="none" stroke="#ffea8b" stroke-width="4"/>
 <path d="M94 81L327 79 396 83 389 106 98 105z" fill="url(#dpLata)"/>
 <path d="M102 87H321L383 88" stroke="#cde7f2" fill="none"/>
 <path d="M156 112L173 189M275 111L269 182" stroke="#a46124" stroke-width="12"/>
 <path d="M153 113L169 188M271 112L266 183" stroke="#e99628" stroke-width="9"/>
 <rect x="132" y="179" width="232" height="23" rx="6" fill="url(#dpLata)"/>
 <path d="M206 116l32 0 15 21 -28 30 -32 -26Z" fill="#fff3b6" stroke="#9b540e" stroke-width="3"/><path d="M201 139L213 123H234L244 137L225 159Z" fill="#0abd94" stroke="none"/><path d="M202 137H243L225 159" fill="#08807b" stroke="none"/>
 <use href="#dpRoda" transform="translate(171 202) scale(.81)"/><use href="#dpRoda" transform="translate(306 202) scale(.81)"/>
 </g>
 <g class="dp-pisca"><use href="#dpFaísca" x="203" y="37"/><use href="#dpFaísca" x="315" y="22"/><use href="#dpFaísca" x="133" y="90"/></g>
 </g>
 <path fill="#33873f" d="M0 208l21 22 -9 -41q27 15 24 40q13 -26 31 -23l-12 34q28 -10 45 0l-14 11 97 21 135 -6 109 -21q-25 -21 -28 -20q29 -6 49 4l-12 -36q25 3 33 32q1 -29 20 -42l1 44 14 -12V305H0Z"/>
 <path fill="#0a644b" d="M0 240q47 6 59 37l35 -27 -4 18 63 -8 -5 16 180 -9 19 -13 37 12 41 -11 16 11q29 -34 69 -34v75H0Z"/>
 <path d="M33 247L21 211Q48 229 33 247M54 239Q61 217 89 220Q77 232 54 239M452 251Q451 218 439 210Q468 226 452 251M465 244L486 217Q489 238 465 244" fill="#aad83d"/>
 </svg>`
}
function dpIcon(tipo){
 const p={
   agua:'<path d="M7 10q3 2 6 0t6 0 6 0M4 16q4 3 8 0t8 0 8 0M7 22q3 2 6 0t6 0 6 0" fill="none" stroke="#72d6ef" stroke-width="2.8"/>',
   navio:'<path d="M4 16h24l-5 9H10z" fill="#ffd166"/><path d="M11 16v-5h10v5m-6 -5V7h4v4" fill="#fff8d5" stroke="#fff8d5" stroke-width="2"/><path d="M8 26h15" stroke="#ffe2a0" stroke-width="2"/>',
   mina:'<g stroke="#fee4b0" stroke-width="3"><path d="M16 3V29M3 16H29M7 7L25 25M25 7L7 25"/><circle cx="16" cy="16" r="9" fill="#3a2351" stroke-width="1.5"/></g><circle cx="13" cy="13" r="3" fill="#fff"/>',
   acerto:'<path d="M16 3L20 11 29 12 22 19 24 28 16 24 8 28 10 19 3 12 12 11Z" fill="#ffe949" stroke="#fffbcd" stroke-width="1.5"/>',
   radar:'<circle cx="16" cy="16" r="12" fill="none" stroke="#7dffda" stroke-width="2"/><circle cx="16" cy="16" r="6" fill="none" stroke="#7dffda"/><path d="M16 16 L27 11A12 12 0 0 0 18 4Z" fill="#59efc8" class="dp-radar"/><circle cx="9" cy="21" r="2.6" fill="#cffb7c"/>',
   pedra:'<path d="M4 12l7 -8h11l6 8 -12 16z" fill="#7effdb" stroke="#fff" stroke-width="2"/><path d="M4 12h24L16 28z" fill="#14caaf"/><path d="M10 12h11L16 26z" fill="#049e94"/>'
 };
 return '<svg aria-hidden="true" viewBox="0 0 32 32" stroke-linecap="round" stroke-linejoin="round">'+p[tipo]+'</svg>'
}
function dpImpacto(tipo){
 const cor=tipo==='explosion'?['#fff6ab','#ff4c1b','#ff9d29']:tipo==='splash'?['#a9f9ff','#defdff','#47ceff']:['#45efc2','#fff787','#fff'];
 return '<span aria-hidden="true" class="dp-burst dp-'+tipo+'"><u></u><b></b>'+range(15).map(i=>'<i style="--dp-angle:'+24*i+'deg;--dp-dist:'+(31+13*(i%4))+'px;background:'+cor[i%3]+'"></i>').join('')+'</span>'
}
function duplaView(animate){
 const mar=m.g===9,d=m.dupla,t=m.turn,won=m.fase==='won';
 const falta=i=>!d.feitas.includes(i);
 const partes=mar?d.frota.flat().filter(falta):[];
 const barcos=mar&&d.frota.filter(n=>!n.some(falta)).length;
 const minas=!mar&&d.minas.filter(i=>!falta(i)).length;
 const ponta=dpTerminou(d)&&m.logs.length<m.qs.length?'Novo mapa na próxima vez':mar?barcos+' de 3 navios afundados':minas+' de 5 minas reveladas';
 const pista=(i,col)=>{
   const n=partes.filter(v=>(col?v%5:Math.floor(v/5))===i).length;
   const nome=col?'Coluna '+(i+1):'Linha '+'ABCDE'[i];
   return '<span class="dp-pista '+(!n?'dp-vazia':'')+'" role="img" aria-label="'+nome+' com '+n+' '+(n===1?'parte escondida':'partes escondidas')+'">'+n+'</span>'
 };
 const casas=range(25).map(i=>{
   const fechada=falta(i),coord=dpCoord(i),livre=fechada&&!won,escolhida=won&&i===t.pick;
   let classe='dp-livre',nome=mar?'Disparar em ':'Explorar ',icone=coord;
   if(!fechada){
     if(mar){
       const barco=d.frota.find(n=>n.includes(i)),afundou=barco&&!barco.some(falta);
       classe=afundou?'dp-afundou':barco?'dp-atingido':'dp-agua';
       nome=afundou?'Navio afundado em ':barco?'Navio atingido em ':'Água em ';
       icone=dpIcon(afundou?'acerto':barco?'navio':'agua');
     }else{
       const perigo=d.minas.includes(i),n=dpVizinhos(i).filter(j=>d.minas.includes(j)).length;
       classe=perigo?'dp-perigo':'dp-segura dp-n'+n;
       nome=perigo?'Mina em ':n+(n===1?' mina vizinha de ':' minas vizinhas de ');
       icone=perigo?dpIcon('mina'):n;
     }
   }
   return (mar&&i%5===0?pista(i/5,false):'')+
    '<button data-i="'+i+'" data-action="'+(mar?'navDisparo':'minaAbrir')+'" class="dp-casa '+classe+(escolhida?' dp-pick':'')+'" aria-label="'+nome+coord+'" title="'+nome+coord+'" '+(livre?'':'disabled')+'>'+icone+
    (escolhida&&animate?dpImpacto(t.dpEfeito):'')+'</button>'
 }).join('');
 const h=mar?'Escolha onde disparar':'Escolha um terreno para explorar';
 const sub=mar?'Os números nas bordas indicam quantas partes dos navios ainda estão escondidas em cada linha e coluna.':'Os números contam as minas vizinhas, inclusive nas diagonais. As minas já descobertas também contam.';
 const placar=mar?[['Água',1],['Acertou',3],['Afundou',5]]:[['Mina',1],['Terreno seguro',3]];
 const html='<div class="dp-palco '+(mar?'dp-mar':'dp-terra')+(animate?' dp-atua':'')+'">'+
 '<div class="dp-cartaz"><div class="dp-topo">'+dpIcon(mar?'radar':'pedra')+'<b>Mapa '+d.mapa+'</b><span>'+ponta+'</span></div>'+
 (mar?dpArteMar():dpArteMina())+
 '<div class="dp-pontos">'+placar.map(([t,p])=>'<span><b>+'+p+'</b>'+t+'</span>').join('')+'</div></div>'+
 '<div class="dp-mapa" role="group" aria-label="'+(mar?'Radar naval':'Campo minado')+'">'+(mar?'<div class="dp-canto" aria-hidden="true">'+dpIcon('radar')+'</div>'+range(5).map(i=>pista(i,true)).join(''):'')+casas+'</div></div>';
 return {h,sub,html}
}
