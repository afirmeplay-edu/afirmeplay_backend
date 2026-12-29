'use strict';window.Arena=(()=>{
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

/* Autocontido. Os três botões são tratados pelo controlador da partida. */
function cenaPenalti(escolha=null, defesa=null, animar=false) {
  const fim=[0,1,2].includes(escolha)&&[0,1,2].includes(defesa);
  const bloqueio=fim && escolha===defesa, dir=fim ? defesa-1 : 0;
  const x=fim ? (escolha-1)*181 : 0, y=fim && escolha===1 ? 124 : 139;
  const rep=(n,draw)=>Array.from({length:n},(_,i)=>draw(i)).join('');
  const duplo=fn=>[1,-1].map(d=>'<g transform="scale('+d+' 1)">'+fn(d)+'</g>').join('');
  const cores=['#e9faff','#ffd53b','#0b71ef','#4cdb8c','#fe696b','#93cdff'];
  const luzes=rep(20,i=>`<circle cx="${i%5*17}" cy="${Math.floor(i/5)*14}" r="5" fill="#fff"/>`);
  const torcida=rep(32,i=>{
    const p=(i*37+1)%113;
    return `<g transform="translate(${(i%8)*14+7+(p%5)-2} ${11+14*Math.floor(i/8)-(p%3)})">
      <path fill="${cores[p%6]}" d="M-5 2a5 4 0 0 1 10 0z"/>
      <circle cy="-4" r="2.6" fill="${['#eea672','#b86b57','#fff0d8','#eac289'][p%4]}"/></g>`;
  });
  const grama=rep(38,i=>`<path d="M${i*59%170} ${(i*61+3)%44}l${i%6-2} -${i%4+2}l4 2" fill="none" stroke="${i%2?'#ddff70':'#005e46'}" stroke-width="1.4"/>`);
  const braco=(lado)=>`
    <g transform="translate(15 -2)">
      <g class="pen-braco" style="--pen-a:${dir===0 ? -73 : lado===dir ? -32 : -49}deg">
        <path d="M5 1Q27 14 46 -7" fill="none" stroke="#752826" stroke-width="14" stroke-linecap="round"/>
        <path d="M5 0Q26 11 45 -8" fill="none" stroke="url(#pen-manga)" stroke-width="11" stroke-linecap="round"/>
        <path d="M-5 -7Q3 -9 13 -4L24 -2L22 11Q13 14 -4 8Z" fill="url(#pen-manga)" stroke="#a73716" stroke-width="1.6"/>
        <path d="M23 -2L21 11" stroke="#083985" stroke-width="5"/>
        <g transform="translate(50 -11) rotate(-23)">
          <rect x="-13" y="-9" width="10" height="19" rx="4" fill="#06419b" stroke="#082461" stroke-width="2"/>
          <path d="M-11 -8V9" stroke="#65e5ff" stroke-width="3"/>
          <path d="M-6 7Q-10 -2 -5 -9Q-4 -19 1 -16L3 -10L14 -10Q20 -9 17 -5Q22 -1 18 2Q20 6 15 7Q14 11 8 10Z" fill="url(#pen-luva)" stroke="#092861" stroke-width="1.6" stroke-linejoin="round"/>
          <path d="M10 -5H17M11 1H18M9 6H16" stroke="#89abdb" stroke-width="1.5" stroke-linecap="round"/>
          <path d="M-1 -4L6 -3L7 3L0 5Z" fill="#268be0"/>
        </g>
      </g>
    </g>`;
  const perna=()=>`
    <path d="M8 22L31 29L37 51" fill="none" stroke="#082b63" stroke-width="17" stroke-linecap="round" stroke-linejoin="round"/>
    <path d="M18 25L31 29L37 51" fill="none" stroke="#bd633c" stroke-width="14" stroke-linecap="round" stroke-linejoin="round"/>
    <path d="M31 32L37 51" stroke="url(#pen-luva)" stroke-width="14"/>
    <path d="M25 36L39 32" stroke="#1977dd" stroke-width="3"/>
    <path d="M6 15Q30 14 35 22L24 37L3 30Z" stroke="#0b205b" stroke-width="2" fill="url(#pen-short)"/>
    <path d="M19 15L30 20" stroke="#ffce26" stroke-width="3"/>
    <path d="M29 49Q30 45 40 46L50 50Q56 56 51 58H30Q27 54 29 49Z" fill="#08366b" stroke="#071c4f" stroke-width="2"/>
    <path d="M32 56H52M36 49L44 52" stroke="#ffd01f" stroke-width="3" stroke-linecap="round"/>`;
  const olho=()=>`
    <ellipse cx="13" cy="-31" rx="9.4" ry="10.5" fill="#fff3e4"/>
    <ellipse cx="11.8" cy="-31.7" rx="6.9" ry="8.4" fill="#51251f"/>
    <ellipse cx="11.5" cy="-33.5" rx="5.1" ry="6.4" fill="#170f25"/>
    <circle cx="9.2" cy="-35.2" r="2.5" fill="#fff"/>
    <circle cx="14.4" cy="-30" r="1.2" fill="#fff"/>
    <path d="M4 -40Q12 -42 19 -46" fill="none" stroke="#351720" stroke-width="4" stroke-linecap="round"/>
    <ellipse cx="21" cy="-21" rx="5" ry="3" fill="#d44439" opacity=".5"/>`;
  const estilo=`--pen-repouso:${dir ? 0 : 26}deg;--pen-alcance:${dir ? 1 : 1.37};--pen-x:${x}px;--pen-y:${y-377}px;--pen-queda:${x*.93}px;--pen-rebate:${x ? x*.42 : -105}px;--pen-gx:${dir*150}px;--pen-gy:${dir ? -15 : -34}px;--pen-ang:${dir*58}deg;--pen-rot:${x<0?-460:460}deg`;
  return `<div class="pen-palco ${fim?(bloqueio?'pen-defesa':'pen-gol'):'pen-pronto'}${fim&&animar?' pen-anima':''}" style="${estilo}">
    <div class="pen-campo">
    <svg viewBox="0 0 1000 440" class="pen-cena" xmlns="http://www.w3.org/2000/svg" aria-hidden="true" focusable="false">
      <defs>
       <linearGradient id="pen-ceu" x2="0" y2="1"><stop stop-color="#0363ea"/><stop offset=".65" stop-color="#35ddff"/><stop offset="1" stop-color="#fffdd1"/></linearGradient>
       <linearGradient id="pen-torcida" x2="0" y2="1"><stop stop-color="#0551ac"/><stop offset="1" stop-color="#001853"/></linearGradient>
       <linearGradient id="pen-grama" x2="0" y2="1"><stop stop-color="#23a643"/><stop offset=".54" stop-color="#7ecb24"/><stop offset="1" stop-color="#1ca344"/></linearGradient>
       <linearGradient id="pen-poste"><stop stop-color="#8eabc5"/><stop offset=".4" stop-color="#fff"/><stop offset=".77" stop-color="#fff"/><stop offset="1" stop-color="#b4d5e8"/></linearGradient>
       <linearGradient id="pen-trave" x2="0" y2="1"><stop stop-color="white"/><stop offset=".58" stop-color="#faffff"/><stop offset="1" stop-color="#a4c2de"/></linearGradient>
       <linearGradient id="pen-manga" x2=".5" y2="1"><stop stop-color="#fff197"/><stop offset=".35" stop-color="#ffb511"/><stop offset=".84" stop-color="#ff6805"/><stop offset="1" stop-color="#df3410"/></linearGradient>
       <linearGradient id="pen-short" x2=".5" y2="1"><stop stop-color="#1f8bf4"/><stop offset=".5" stop-color="#1053bb"/><stop offset="1" stop-color="#0a2461"/></linearGradient>
       <linearGradient id="pen-luva" x2=".4" y2="1"><stop stop-color="white"/><stop offset=".6" stop-color="#effaff"/><stop offset="1" stop-color="#99bded"/></linearGradient>
       <radialGradient id="pen-pele" cx=".42" cy=".4" r=".62"><stop stop-color="#ffc57d"/><stop offset=".67" stop-color="#d97a49"/><stop offset="1" stop-color="#9e4631"/></radialGradient>
       <radialGradient id="pen-cabelo" cx=".4" cy=".2" r=".7"><stop stop-color="#773e2a"/><stop offset=".7" stop-color="#391c24"/><stop offset="1" stop-color="#1a1423"/></radialGradient>
       <radialGradient id="pen-brilho"><stop stop-color="#fff"/><stop offset=".3" stop-color="#c3faff" stop-opacity=".85"/><stop offset="1" stop-color="#74e9ff" stop-opacity="0"/></radialGradient>
       <radialGradient id="pen-bola" cx=".34" cy=".22" r=".79"><stop stop-color="white"/><stop offset=".58" stop-color="#f7fbff"/><stop offset=".82" stop-color="#b6d4eb"/><stop offset="1" stop-color="#5c86b8"/></radialGradient>
       <radialGradient id="pen-preto" cx=".33" cy=".22" r=".8"><stop stop-color="#47516c"/><stop offset=".64" stop-color="#131b36"/><stop offset="1" stop-color="#040a1b"/></radialGradient>
       <radialGradient id="pen-sombra"><stop stop-color="#002a3c" stop-opacity=".76"/><stop offset="1" stop-color="#003f2c" stop-opacity="0"/></radialGradient>
       <pattern id="pen-rede" patternUnits="userSpaceOnUse" width="18" height="18"><path d="M0 0L18 18M0 18L18 0" stroke="#f8ffff" stroke-width="1.1" stroke-opacity=".72"/></pattern>
       <pattern id="pen-gente" patternUnits="userSpaceOnUse" width="112" height="56">${torcida}</pattern>
       <pattern id="pen-folhas" patternUnits="userSpaceOnUse" width="170" height="44">${grama}</pattern>
       <clipPath id="pen-couro"><circle r="34"/></clipPath>
      </defs>
      <rect width="1000" height="229" fill="url(#pen-ceu)"/>
      <ellipse cx="505" cy="117" rx="413" ry="134" fill="url(#pen-brilho)" opacity=".72"/>
      <g transform="translate(500 0)">
        ${duplo(()=>`
         <path d="M115 98Q149 74 192 80Q219 49 263 70Q305 40 360 66L400 121Z" fill="#e0faff" opacity=".7"/>
         <path d="M61 110Q139 80 219 98Q270 74 334 87L395 134Z" fill="#f2ffff"/>
         <g transform="translate(303 23) rotate(15)">
           <path d="M35 25L25 115M35 25L47 115" stroke="#175f9e" stroke-width="5"/>
           <rect x="-9" y="-9" width="86" height="60" rx="7" fill="#004a95" stroke="#bae7ff" stroke-width="2"/>
           <ellipse cx="33" cy="19" rx="98" ry="77" fill="url(#pen-brilho)"/>
           ${luzes}
           <path d="M22 -16L26 9L56 14L27 17L24 41L21 17L-8 14L20 11Z" fill="white"/>
         </g>
         <path d="M0 138Q250 140 515 49V249H0Z" fill="url(#pen-torcida)"/>
         <path d="M0 138Q250 140 515 49" fill="none" stroke="#7fdcff" stroke-width="11"/>
         <path d="M0 138Q250 140 515 49" fill="none" stroke="#fff" stroke-width="5"/>
         <path d="M0 146Q250 148 515 63V222H0Z" fill="url(#pen-gente)" opacity=".87"/>
         <path d="M0 184Q241 186 515 139" stroke="#08326a" stroke-width="12" fill="none"/>
         <path d="M0 184Q241 186 515 139" stroke="#4791ec" stroke-width="5" fill="none"/>
         <path d="M0 184Q241 186 515 139" stroke="#fff" stroke-dasharray="15 32" stroke-width="3.5" fill="none"/>
         <path d="M361 225L388 219L435 92L419 98Z" fill="#96bce1" opacity=".54"/>
         <path d="M460 193L421 121" stroke="white" stroke-width="2"/>
         <path d="M420 119Q402 119 389 142Q378 151 363 152L382 184Q403 179 409 162Q422 148 437 147Z" fill="#1abb68"/>
         <path d="M408 137L431 145L402 168L379 161Z" fill="#ffe740"/><circle cx="404" cy="152" r="10" fill="#144aa1"/>
         <path d="M337 211L354 174" stroke="#fff" stroke-width="2"/>
         <path d="M353 173Q342 180 329 171Q323 166 304 172L294 197Q308 192 323 201Q336 205 342 199Z" fill="#ffd321"/>
         <path d="M0 218Q338 218 512 208V246H0Z" fill="#093371" stroke="#93d9ff" stroke-width="4"/>
         <path d="M0 221Q338 221 512 211V239H0Z" fill="url(#pen-short)"/>
         ${rep(6,i=>`<g transform="translate(${260+i*44} ${222-i*1.2}) skewX(-24)"><rect width="24" height="14" rx="3" fill="${i%2?'#51e2ff':'#fedc2f'}"/></g>`)}
        `)}
      </g>
      ${rep(21,i=>`<path transform="translate(${28+i*127%947} ${4+i*47%72}) rotate(${i*79})" d="M-2 -5L3 -4L2 5L-3 4Z" fill="${['#ffec37','#fff','#68ff9e','#ff7843'][i%4]}"/>`)}
      <path d="M0 240H1000V440H0Z" fill="url(#pen-grama)"/>
      <path d="M0 246H1000M0 269H1000M0 319H1000M0 412H1000" fill="none" stroke="#eaff54" stroke-width="9" opacity=".1"/>
      <path d="M0 246H1000V266H0ZM0 293H1000V333H0ZM0 391H1000V440H0Z" fill="#007c58" opacity=".2"/>
      <path d="M0 288H1000M99 289L-18 357H1018L901 289" stroke="#f3ffd8" stroke-width="4" fill="none" opacity=".95"/>
      <path d="M0 274H1000V440H0Z" fill="url(#pen-folhas)" opacity=".22"/>
      <path d="M223 290L253 339L841 339L778 290H755L809 333H269L239 290Z" fill="#104552" opacity=".23"/>
      <path d="M225 88H775V289L751 271H249L225 289Z" fill="#002850" opacity=".33"/>
      <path d="M249 104H751V271H249Z" fill="url(#pen-rede)"/>
      <path d="M225 88H775V289L751 271V104H249V271L225 289ZM225 88L249 104M775 88L751 104" fill="url(#pen-rede)" stroke="#cfebff" stroke-width="2"/>
      <path d="M249 271H751" stroke="#e5ffff" stroke-width="2"/>
      <path d="M224 287V88H776V287" stroke="#064582" stroke-width="18" stroke-linejoin="round" stroke-linecap="round" fill="none" opacity=".5"/>
      <rect x="217" y="82" width="14" height="210" rx="5" fill="url(#pen-poste)"/>
      <rect x="769" y="82" width="14" height="210" rx="5" fill="url(#pen-poste)"/>
      <rect x="217" y="81" width="566" height="15" rx="6" fill="url(#pen-trave)"/>
      <g transform="translate(500 290)"><ellipse class="pen-sombra-g" rx="84" ry="13" fill="url(#pen-sombra)"/></g>
      <g transform="translate(500 235)">
       <g class="pen-goleiro"><g class="pen-respira">
         ${duplo(perna)}
         <rect x="-14" y="13" width="28" height="17" rx="8" fill="url(#pen-short)"/>
         ${duplo(braco)}
         <path d="M-18 -10Q-24 -3 -19 5L-16 21Q-3 24 16 21L19 5Q24 -3 18 -10Z" fill="url(#pen-manga)" stroke="#932e19" stroke-width="2"/>
         <path d="M-16 15Q1 18 16 15L15 19H-15Z" fill="#f2a20a"/>
         <path d="M-13 -5L0 6L13 -5" fill="#08346c"/>
         <path d="M7 4L15 3V9L11 12L7 9Z" fill="#117ce9" stroke="#fff" stroke-width="1"/>
         <g class="pen-cabeca">
          ${duplo(()=>'<ellipse cx="29" cy="-32" rx="7" ry="10" fill="#b35837" stroke="#7b302c" stroke-width="1.7"/><ellipse cx="30" cy="-33" rx="3.5" ry="5" fill="#94432c"/>')}
          <path d="M-31 -42Q-34 -69 0 -69Q34 -69 31 -42L29 -25Q28 -7 0 -5Q-28 -7 -29 -25Z" fill="url(#pen-pele)" stroke="#753124" stroke-width="2"/>
          <path d="M-31 -33Q-43 -38 -38 -51Q-44 -65 -31 -67Q-29 -78 -17 -75Q-9 -85 4 -78Q13 -84 20 -75Q34 -79 34 -66Q44 -61 38 -51Q42 -39 31 -33L27 -48Q18 -47 17 -55Q9 -49 1 -54Q-7 -46 -17 -52Q-20 -47 -27 -49Z" fill="url(#pen-cabelo)" stroke="#251526" stroke-width="2"/>
          <path d="M-34 -62Q-32 -67 -25 -67Q-24 -74 -15 -71M-10 -74Q-5 -78 0 -74" fill="none" stroke="#ba7652" stroke-width="3" stroke-linecap="round" opacity=".45"/>
          ${duplo(olho)}
          <path d="M-3 -24Q0 -21 3 -24" stroke="#9e462a" stroke-width="2.5" stroke-linecap="round" fill="none"/>
          <path d="M-8 -17Q0 -15 8 -18Q1 -8 -8 -17" fill="#fff" stroke="#833526" stroke-width="1.5" stroke-linejoin="round"/>
         </g>
       </g></g>
      </g>
      <ellipse cx="500" cy="408" rx="24" ry="6" fill="white" opacity=".9"/>
      <g transform="translate(500 409)"><ellipse class="pen-sombra-b" rx="56" ry="11" fill="url(#pen-sombra)"/></g>
      ${fim?`<g transform="translate(${500+x} ${y})"><g class="pen-flash">
       <ellipse rx="77" ry="72" fill="url(#pen-brilho)"/>
       ${rep(13,i=>`<path transform="rotate(${i*360/13})" d="M-3 -26L0 -${49+i*7%21}L3 -26Z" fill="${i%2?'#fff':'#ffe655'}"/>`)}
      </g></g>`:''}
      <g transform="translate(500 377)">
       <g class="pen-chute">
        <circle r="34.6" fill="url(#pen-bola)" stroke="#074275" stroke-width="1"/>
        <g clip-path="url(#pen-couro)">
         <path d="M-6 -8L-13 -23L-30 -25M10 -6L19 -18L12 -34M12 6L27 13L37 7M-4 14L-7 29L-23 36M-14 5L-28 8L-31 23M-33 -14L-28 8M-13 -23L12 -34M19 -18L35 -8M27 13L18 32L-7 29" fill="none" stroke="#556680" stroke-width="1.1"/>
         <path d="M0 -12L13 -5L10 10L-5 15L-15 2L-10 -8Z M-13 -23L-19 -36L-38 -25L-31 -13L-22 -13Z M5 -35L20 -17L33 -15L27 -35Z M26 9L36 3L38 23L23 33L18 24Z M-9 28L2 36L-19 38L-24 30Z M-28 8L-36 1L-39 19L-30 24L-23 18Z" fill="url(#pen-preto)"/>
         <ellipse cx="-11" cy="-20" rx="11" ry="5" transform="rotate(-30 -11 -20)" fill="white" opacity=".44"/>
        </g>
       </g>
      </g>
    </svg>
    ${fim?'':['Esquerda','Meio','Direita'].map((nome,i)=>`<button type="button" class="pen-alvo" data-action="chutar" data-i="${i}" style="left:${[31.9,50,68.1][i]}%"><span class="pen-mira" aria-hidden="true"></span>${nome}</button>`).join('')}
    </div>
  </div>`;
}

// Ilustrações próprias para o circuito e o lançamento. Todos os elementos são locais.
function vPintura(id, cores, x='0%', y='100%'){
 return '<linearGradient id="'+id+'" x2="'+x+'" y2="'+y+'">'+cores.split(' ').map((c,i,a)=>'<stop offset="'+i/(a.length-1)+'" stop-color="'+c+'"/>').join('')+'</linearGradient>'
}
function vKart(id,cor,num){
 const paint=k=>'url(#'+id+k+')',dark='#111f3d';
 const roda=(x,y,r)=>`<g transform="translate(${x},${y}) scale(${r/39})">
 <ellipse cx="-4" cy="0" rx="43" ry="39" fill="#111629"/>
 <circle r="38" fill="${paint('borracha')}" stroke="#14192a" stroke-width="2"/>
 <path d="M-34 -7A35 35 0 0 1 26 -24" fill="none" stroke="#73829d" stroke-width="3"/>
 <circle r="27" fill="#1a1b2f" stroke="#090e20" stroke-width="3"/>
 <g class="vc-giro"><circle r="22" fill="#08152c" stroke="${paint('metal')}" stroke-width="4"/>
 ${range(6).map(i=>`<path d="M-5 0L0 -21L7 -22L4 -15L3 0Z" fill="#e8f2ff" transform="rotate(${60*i})"/>`).join('')}</g>
 <circle r="10" fill="#102346" stroke="#7d99b6" stroke-width="2"/><circle r="6" fill="#ffc037" stroke="#fd7d0b" stroke-width="2"/>
 </g>`;
 return `<svg viewBox="0 0 336 192" aria-hidden="true" class="vc-kart">
 <defs>
 ${vPintura(id+'body','#f7ffff '+cor+' '+cor+' #0b1740')}
 ${vPintura(id+'glass','#2fc8fa #53fcff #158fcb #204694 #182d60','35%')}
 ${vPintura(id+'metal','#fff #b7d4eb #7897be #3a5984')}
 ${vPintura(id+'borracha','#5c6479 #34394b #101321 #1c1f2a')}
 ${vPintura(id+'gold','#fff394 #ffb812 #fc660d')}
 </defs>
 <ellipse cx="169" cy="176" rx="147" ry="12" fill="#06152c" fill-opacity=".46"/>
 <g class="vc-piloto" stroke="${dark}" stroke-width="4" stroke-linejoin="round">
 <path fill="${paint('body')}" d="M55 113L22 55H9V41L73 46L87 99Z"/>
 <path fill="#fff" stroke="none" d="M28 61L72 63L74 69L31 67Z"/>
 <path fill="${paint('gold')}" d="M10 40Q5 42 11 56L66 57L79 47L71 38Z"/>
 <path fill="${paint('metal')}" d="M53 133L8 126L12 109L68 114M18 111L20 91L44 92L51 108Z"/>
 <ellipse cx="12" cy="118" rx="6" ry="9" fill="#172541"/>
 <path fill="${paint('metal')}" d="M46 112L55 82L90 83L128 133Z"/>
 <path fill="${dark}" d="M71 125L72 79Q72 69 88 68L130 108L180 115L231 134L259 150H84Z"/>
 <path fill="${paint('body')}" d="M111 126Q90 82 125 80L157 81L181 130Z"/>
 <path fill="#f9fdff" d="M127 85Q134 79 143 82L174 99L196 96L198 113L164 115Q106 105 127 85"/>
 <path fill="${paint('body')}" d="M126 86Q135 78 149 89L169 100L160 113Q108 105 126 86"/>
 <path d="M182 81L212 109M196 94L180 129" stroke-width="8" stroke-linecap="round"/>
 <path d="M180 96Q183 79 194 87L202 96Q210 112 186 111Z" fill="${paint('gold')}"/>
 <path d="M105 84Q77 63 98 29Q107 9 134 7Q175 3 186 40L191 73L169 95Z" fill="${paint('body')}"/>
 <path fill="#fff" stroke="none" d="M94 46Q99 13 132 12Q160 10 173 27Q120 12 94 46M94 57L113 54L115 61L96 65Z"/>
 <path fill="${paint('gold')}" stroke="none" d="M110 21Q117 8 148 9L170 37L158 41L140 16Q124 16 110 21Z"/>
 <path fill="${paint('glass')}" d="M117 51Q120 35 180 31Q194 34 193 63L187 70L133 77L119 71Z"/>
 <path d="M165 37L148 72L138 72L154 39ZM172 37L155 71L159 70L177 36Z" fill="#fff" opacity=".55" stroke="none"/>
 <circle r="10" cx="119" cy="59" fill="${paint('metal')}"/><circle r="4" cx="119" cy="59" fill="${dark}" stroke="none"/>
 <path d="M132 77L192 63L195 82L176 95L140 90Z" fill="${paint('body')}"/>
 <path d="M158 79L183 73M161 85L183 79" stroke-width="3"/>
 <path fill="${paint('metal')}" d="M56 146L286 134L313 160L309 171H52Z"/>
 <path fill="${paint('body')}" d="M46 123L64 99Q110 98 119 110L139 124L191 120L209 90Q215 84 231 89L257 109L302 126L320 152L297 162H50Z"/>
 <path d="M111 115L140 134L189 132L218 98L227 99L209 136L219 145H100Z" fill="#e2fafb" stroke="none"/>
 <path fill="${paint('gold')}" stroke="none" d="M96 135L163 148L198 146L225 111L223 146L211 159H95ZM249 107L294 125L307 144L279 135Z"/>
 <path fill="#fff" stroke="none" d="M208 95L221 89L251 113L239 111Z"/>
 <path fill="${paint('gold')}" d="M275 148L322 145Q338 156 322 164L272 168Z"/>
 <path fill="#fff" d="M303 130L314 133L317 142H304Z" stroke-width="2"/>
 <path fill="${paint('metal')}" d="M87 164L222 161L215 171L90 173Z"/>
 <path fill="#fff" d="M119 120Q129 114 149 115L181 116L171 149L126 149Z" stroke-width="3"/>
 <text x="148" y="142" fill="${dark}" font-size="30" font-family="Arial,sans-serif" font-weight="900" font-style="italic" stroke="none" text-anchor="middle">${num}</text>
 </g>${roda(77,142,40)}${roda(255,147,35)}
 </svg>`
}
function vAtleta(c,i){
 const pele=['#9c471f','#be6427','#743d29','#bb501f'][i%4];
 return `<svg viewBox="0 0 112 112" class="vc-atleta" aria-hidden="true">
 <ellipse cx="52" cy="104" rx="44" ry="5" fill="#431924" opacity=".34"/>
 <g fill="none" stroke-linejoin="round" stroke-linecap="round">
 <g class="vc-pernaB"><path d="M52 62L69 76L76 96" stroke="${pele}" stroke-width="11"/><path d="M75 94L86 94" stroke="#17254b" stroke-width="12"/><path d="M71 99H91" stroke="#fff" stroke-width="4"/></g>
 <path class="vc-bracoA" d="M62 41L84 60L96 42" stroke="${pele}" stroke-width="9"/>
 <g class="vc-pernaA"><path d="M53 61L32 83L12 74" stroke="${pele}" stroke-width="11"/><path d="M15 74L11 86" stroke="#17254b" stroke-width="12"/><path d="M13 69L5 90" stroke="#fff" stroke-width="4"/></g>
 <path d="M60 42L50 60" stroke="${c}" stroke-width="30"/>
 <path d="M39 48L60 60" stroke="white" stroke-width="5"/>
 <path d="M44 61L58 69M44 58L38 67" stroke="#18294e" stroke-width="17"/>
 <path class="vc-bracoB" d="M56 38L33 38L23 54" stroke="${pele}" stroke-width="10"/>
 </g>
 <ellipse cx="73" cy="20" rx="16" ry="17" fill="${pele}"/>
 <path d="M58 27Q38 2 77 2Q90 2 91 11L67 15L64 26Z" fill="#25203a"/>
 <path d="M53 16L88 10L90 16L55 21Z" fill="#ffdc27"/><circle cx="82" cy="21" r="2.4" fill="#172346"/><path d="M80 29Q85 32 88 27" stroke="#fff" fill="none" stroke-width="2"/>
 </svg>`
}
function pistaNova(animate=false){
 const kart=m.g===2, meta=Math.max(1,Math.ceil(m.qs.length/m.n)*(kart?2:1)),last=m.logs[m.logs.length-1];
 return `<section class="vc-track ${kart?'':'vc-gincana'} ${m.n>4?'vc-muitos':m.n>2?'vc-varios':''}" aria-label="Posição das equipes na pista">
 ${m.names.map((nome,i)=>{
  const pts=stats(m,i).pts,anda=m.logs[i].passos>0;
  const x=val=>Math.min(100,val/meta*100)+'%';
  return `<div class="vc-faixa ${anda?'vc-avanca':''}" style="--vc-cor:${colors[i]};--vc-chega:${x(pts)};--vc-parte:${x(pts-(anda?m.logs[i].passos:0))}" aria-label="${e(nome)}, ${pts} de ${meta} casas">
    <span class="vc-nome"><b>${i+1}</b><strong>${e(nome)}</strong></span>
    <div class="vc-trilho"><div class="vc-pos">${kart?vKart('vcp'+i,colors[i],i+1):vAtleta(colors[i],i)}</div></div>
    <b class="vc-pontos">${pts}</b></div>`
 }).join('')}
 </section>`
}
function vCidade(){
 return `<svg class="vc-cidade" viewBox="0 0 1100 220" preserveAspectRatio="none" aria-hidden="true">
 <path d="M0 95L40 66L102 90L158 73L192 76L253 45L323 84L423 55L478 88L559 48L620 87L662 50L779 86L821 50L906 79L967 53L1100 96V190H0Z" fill="#827cdc"/>
 ${range(36).map(i=>{const top=43+(i*i*13+i*17)%84;
 return `<g transform="translate(${i*31},${top})"><rect width="29" height="126" fill="${['#475ab0','#5e60a3','#254d99'][i%3]}"/><path d="M0 0H29V126H22V4H0Z" fill="#dcc2e7" opacity=".36"/><path d="M5 6V90M11 22V98M17 8V92" stroke="${i%2?'#ffc18e':'#92b1da'}" stroke-width="3" stroke-dasharray="5 6" opacity=".75"/></g>`}).join('')}
 <path d="M0 195L32 149L70 142L124 154L249 124L287 149L318 126L415 158L502 139L615 142L758 129L831 153L872 130L917 147L992 133L1100 159V206H0Z" fill="#1d3977"/>
 <path d="M0 163H1100V203H0Z" fill="#172d63"/>
 <path d="M0 150H1100M0 159H1100M0 168H1100" fill="none" stroke="#b3c3e8" stroke-width="2"/>
 <path d="M0 156H1100" stroke="#435584" stroke-width="31" stroke-dasharray="4 54"/>
 <path d="M0 178H1100" stroke="#bfe9ff" stroke-width="4"/>
 <path d="M0 198H1100" stroke="#344370" stroke-width="39"/>
 <path d="M0 206H1100" stroke="#202850" stroke-width="16"/>
 ${range(9).map(i=>`<path d="M${19+122*i} 187h19l-10 9 10 9h-19l-10-9zm25 0h19l-10 9 10 9h-19l-10-9z" transform="translate(1100 0) scale(-1 1)" fill="#8afaff"/>`).join('')}
 </svg>`
}
function vCircuito(animate){
 const t=m.turn,won=m.fase==='won',pts=won?m.logs[t.idx].pts:null,crash=pts===0;
 const road=`<div class="vc-panorama ${won?'vc-fim':''} ${won&&animate?(crash?'vc-freia':'vc-acelera'):''}">
 <div class="vc-fundo"><div class="vc-sol"></div>${vCidade()}</div>
 <div class="vc-chao"></div>
 <div class="vc-riscos">${range(10).map(i=>`<i style="--k:${i};top:${7+i*9}%;width:${6+(i*7)%16}%;animation-delay:-${i*77}ms"></i>`).join('')}</div>
 <div class="vc-carrinho">
 <div class="vc-fumaca">${range(7).map(i=>`<i style="animation-delay:${i*.08}s"></i>`).join('')}</div>
 ${!crash&&won?`<svg class="vc-jet" aria-hidden="true" viewBox="0 0 190 55"><path fill="#14f4fa" d="M190 9L191 42L21 55L86 38L0 21L122 24L45 0Z"/><path fill="#fffda6" d="M186 18L186 37L99 43L123 36L57 23L138 26L114 13Z"/></svg>`:''}
 ${vKart('vcbon',colors[t.team],t.team+1)}</div>
 ${crash?'<div class="vc-barreira"><i></i><b>!</b></div>':''}
 </div>`;
 const pistas=`<div class="vc-pistas">${range(3).map(i=>{
 const label=won?(t.hidden[i]?'2 casas':'Obstáculo'):'Pista '+(i+1),f=won&&t.pick===i;
 return `<button class="vc-op ${f?'vc-eu':''}" data-action="turbo" data-i="${i}" ${won?'disabled':''}><svg viewBox="0 0 40 24" aria-hidden="true"><path d="M0 2H8L15 12L8 22H0L7 12ZM12 2H20L27 12L20 22H12L19 12ZM24 2H32L39 12L32 22H24L31 12Z" fill="currentColor"/></svg><b>${label}</b></button>`
 }).join('')}</div>`;
 return {h:'Segurança ou turbo?',sub:'Garanta uma casa ou arrisque o turbo. Duas pistas valem 2 casas e uma tem um obstáculo.',html:road+pistas+(won?'':btn('safe','Avançar uma casa','ok','theme'))}
}
function vFoguete(){
 return `<svg viewBox="0 0 220 338" aria-hidden="true" class="vc-foguete">
 <defs>
 ${vPintura('vcMetal','#466c9a #c2efff #fff #fff #a1bce5 #406499','100%','0%')}
 ${vPintura('vcAco','#143168 #7087c2 #c8e8ff #3055a0 #102653','100%','0%')}
 ${vPintura('vcVermelho','#ae1b55 #ff4039 #ffa666 #f92934 #86115a','100%','0%')}
 ${vPintura('vcCabine','#9efff7 #00bcff #0059c1 #242161','40%')}
 ${vPintura('vcPropulsor','#fff #62ffff #61b0ff #7d39de')}
 ${vPintura('vcBrasa','#eedcff #fffb63 #ff8e2a #e9375a')}
 </defs>
 <g class="vc-queima">
 <path d="M75 213Q55 248 95 300L88 282L110 336L130 285L127 306Q152 257 144 214Z" fill="url(#vcBrasa)"/>
 <path fill="#ffed62" d="M83 217Q76 241 101 292L98 274L111 311L125 268L121 283Q140 253 135 217Z"/>
 <path d="M85 224Q98 261 111 278L135 225Z" fill="#fff"/>
 <path fill="url(#vcPropulsor)" d="M32 224L37 249L40 243L46 272L58 224ZM161 224L169 248L171 242L176 271L187 224Z"/>
 </g>
 <g stroke="#102249" stroke-width="3.5" stroke-linejoin="round">
 <path d="M68 134Q13 155 23 237L42 217L87 207ZM152 134Q206 155 197 237L176 217L130 207Z" fill="url(#vcVermelho)"/>
 <path d="M33 202H59L63 224H30ZM161 202H187L190 224H157ZM83 190H138L148 229H72Z" fill="url(#vcAco)"/>
 <path d="M79 216H141M33 215H58M160 215H186" stroke="#7dfcff" stroke-width="5"/>
 <path d="M68 210Q29 71 110 6Q190 71 152 210Z" fill="url(#vcMetal)"/>
 <path d="M110 6Q143 28 151 68Q110 56 69 68Q80 29 110 6Z" fill="url(#vcVermelho)"/>
 <path d="M109 16Q82 40 82 57L92 54Q89 46 109 16" stroke="none" fill="#fff" opacity=".7"/>
 <path d="M65 77Q110 66 155 77M61 152Q110 164 159 152" stroke-width="2" stroke="#89a3c4" fill="none"/>
 <circle cx="110" cy="115" r="31" fill="url(#vcAco)"/>
 <circle cx="110" cy="115" r="24" fill="url(#vcCabine)"/>
 <path d="M93 108A18 18 0 0 1 110 97" fill="none" stroke="white" stroke-width="6" stroke-linecap="round"/>
 <path d="M98 130Q110 114 131 113Q128 133 111 134Z" fill="#fff" stroke="none" opacity=".18"/>
 <path d="M63 164Q111 177 157 164L151 188Q110 200 68 188Z" fill="url(#vcVermelho)" stroke-width="2"/>
 <path d="M106 169Q110 157 114 169Q123 209 111 235Q96 213 106 169Z" fill="url(#vcVermelho)"/>
 </g></svg>`
}
function vEspaco(animate){
 const t=m.turn,won=m.fase==='won';
 return {h:'Abasteça o foguete',sub:'Pare o marcador na faixa amarela para ganhar 3 pontos.',html:`<div class="vc-missao ${won?'vc-voo':''} ${won&&animate?'vc-decolar':''}">
 <div class="vc-cosmos" aria-hidden="true">
 <svg class="vc-estrelas" viewBox="0 0 800 250" preserveAspectRatio="xMidYMid slice">
 ${range(98).map(i=>`<circle cx="${(i*293)%800}" cy="${(i*i*23+i*71)%249}" r="${.5+((i*11)%13)/9}" fill="${['#fefafe','#b1c8ff','#9ff9ff'][i%3]}" opacity="${.4+i%7/10}"/>`).join('')}
 ${range(12).map(i=>`<path d="M0 -8L1 -1L7 0L1 1L0 8L-1 1L-7 0L-1 -1Z" transform="translate(${(i*269+104)%800} ${(i*77+51)%250})" fill="#ffffff" opacity=".94"/>`).join('')}
 </svg>
 <svg class="vc-planeta" viewBox="0 0 280 180">
 <defs><clipPath id="vcPlaneta"><circle cx="140" cy="89" r="66"/></clipPath>
 <radialGradient id="vcTons" cx=".28" cy=".16" r=".88"><stop offset="0" stop-color="#ffeb9b"/><stop offset=".48" stop-color="#ff995d"/><stop offset=".8" stop-color="#f35487"/><stop offset="1" stop-color="#9e39bc"/></radialGradient></defs>
 <g transform="rotate(-22 140 89)">
 <ellipse cx="140" cy="89" rx="133" ry="23" fill="none" stroke="#d1c9ff" stroke-width="9" opacity=".72"/>
 <circle cx="140" cy="89" r="66" fill="url(#vcTons)"/>
 <g clip-path="url(#vcPlaneta)" fill="none">
 <path d="M68 41Q140 66 209 42M64 62Q140 88 214 66M76 117Q140 140 213 114" stroke-width="8" stroke="#fff8ac" opacity=".35"/>
 <path d="M76 85Q127 115 215 91M59 126Q140 153 215 127" stroke-width="6" stroke="#cc4d88" opacity=".45"/>
 </g><path d="M7 89A133 23 0 0 0 273 89" stroke="#ffeca9" stroke-width="9" fill="none"/>
 <path d="M13 100Q91 148 268 102" stroke="#ffc2c7" fill="none" stroke-width="3"/>
 </g></svg>
 <div class="vc-satelite"></div><div class="vc-areia"></div>
 <div class="vc-nave">${vFoguete()}</div></div>
 <div class="meter vc-carga"><div>1</div><div>2</div><div>3</div><div>2</div><div>1</div><span id="needle" ${won?'style="animation:none;left:'+t.pos+'%"':''}></span></div>
 </div>`+(won?'':'<div class="row center">'+btn('safe','Garantir 2 pontos')+btn('fuel','Parar marcador','pause','theme')+'</div>')}
}
function velocidadeView(animate){return m.g===2?vCircuito(animate):vEspaco(animate)}

// Cartas grandes, sempre iguais em todos os sistemas.
function figuraAnimal(animal,i){
 const tipo=['🐒','🐘','🦁'].indexOf(animal),id='bicho'+i;
 const dupla=(s)=>s+'<g transform="translate(160,0) scale(-1,1)">'+s+'</g>';
 const grad=(n,a,b)=>'<radialGradient id="'+id+n+'" cx=".42" cy=".29" r=".72"><stop stop-color="'+a+'"/><stop offset="1" stop-color="'+b+'"/></radialGradient>';
 const corpo='url(#'+id+'a)',miolo='url(#'+id+'b)';
 const nomes=['Macaco','Elefante','Leão'];
 const pal=[['#c38346','#702a20','#ffeeab','#ffa958'],['#a5d7ff','#5267ac','#ffcfdb','#be6283'],['#ffe888','#f39020','#ed7944','#a4270b']][tipo];
 const olho=dupla('<ellipse cx="58" cy="72" rx="10" ry="12.5" fill="#291921"/><circle cx="55" cy="67" r="4" fill="white"/><circle cx="63" cy="77" r="1.8" fill="#fff"/><path d="M46 53q8-7 17-3" fill="none" stroke="#46212f" stroke-width="4" stroke-linecap="round"/><ellipse cx="44" cy="88" rx="8" ry="4.4" fill="#e85e58" opacity=".53"/>');
 let forma;
 if(!tipo)forma=dupla(`<circle cx="27" cy="74" r="25" fill="${corpo}"/><circle cx="27" cy="73" r="17" fill="${miolo}"/>`)+
 `<path d="M26 76Q20 28 65 21Q70 15 57 7Q68 4 82 16Q94 6 107 14L99 21Q134 31 134 73Q134 129 80 130Q26 129 26 76Z" fill="${corpo}"/><path d="M80 50C50 20 12 62 40 89C31 138 130 138 120 89C149 57 108 21 80 50" fill="${miolo}"/>`+olho+
 `<path d="M60 98q20 12 40 0Q82 131 60 98" fill="#582018"/><path d="M71 109q8-5 18 0Q80 118 71 109" fill="#ff737a"/><ellipse cx="76" cy="89" rx="2" ry="3.3" fill="#492327"/><ellipse cx="84" cy="89" rx="2" ry="3.3" fill="#492327"/>`;
 if(tipo===1)forma=dupla(`<ellipse cx="31" cy="64" rx="30" ry="43" fill="${corpo}"/><ellipse cx="29" cy="63" rx="22" ry="33" fill="${miolo}"/><path d="M47 83q-2 22-14 23q15 10 26-6" fill="#fffaf0"/>`)+
 `<ellipse cx="80" cy="62" rx="48" ry="51" fill="${corpo}"/><path d="M69 20Q63 2 73 2L80 15Q88 4 96 7L89 22" fill="#7393d2"/>`+olho+
 `<path d="M66 91Q64 140 102 137Q130 136 130 111Q119 100 111 108Q102 129 95 112L95 90" fill="${corpo}"/><ellipse cx="121" cy="108" rx="10" ry="4" fill="#3d4876"/><path d="M73 93h13M73 101h12M76 110h9" fill="none" stroke="#5878b7" stroke-width="2.5" stroke-linecap="round"/>`;
 if(tipo===2)forma=`<path fill="${miolo}" d="M80 1L98 11L123 9L130 23L147 31L144 50L156 68L146 87L147 105L126 115L117 132L97 130L80 140L65 130L44 131L35 115L11 104L14 86L3 65L15 49L11 30L32 23L40 8L63 11Z"/>`+
 dupla(`<circle cx="39" cy="40" r="18" fill="${corpo}"/><circle cx="40" cy="40" r="11" fill="#a74521"/>`)+`<ellipse cx="80" cy="74" rx="50" ry="48" fill="${corpo}"/>`+olho+
 `<ellipse cx="80" cy="100" rx="26" ry="19" fill="#fff1bc"/><path d="M68 84Q80 79 92 84Q80 108 68 84" fill="#45202a"/><path d="M80 92v8M65 101q8 8 15-1q7 9 15 1" fill="none" stroke="#47281c" stroke-width="3" stroke-linecap="round"/>`+dupla('<circle cx="59" cy="97" r="2.2" fill="#ae6c36"/><circle cx="52" cy="103" r="1.7" fill="#ae6c36"/>');
 return '<svg class="saf-face" role="img" aria-label="'+nomes[tipo]+'" viewBox="0 0 160 144"><defs>'+grad('a',pal[0],pal[1])+grad('b',pal[2],pal[3])+'</defs>'+forma+'</svg>'
}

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
 (fim?'<g class="par-placar-centro" fill="#50156d"><text y="7" font-size="54" text-anchor="middle" font-weight="800">+'+parSetores[t.pick]+'</text><text y="31" text-anchor="middle" font-size="17" font-weight="800">'+(parSetores[t.pick]===1?'ESTRELA':'ESTRELAS')+'</text></g>':'')+'</g>';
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

const dpCoord=i=>'ABCDE'[Math.floor(i/5)]+(1+i%5);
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
 const ponta=(d.fim?'Novo mapa a seguir':d.contagem+(mar?' de 3 navios afundados':' de 5 minas reveladas'));const pista=(i,col)=>{
   const n=(col?d.colunas:d.linhas)[i];
   const nome=col?'Coluna '+(i+1):'Linha '+'ABCDE'[i];
   return '<span class="dp-pista '+(!n?'dp-vazia':'')+'" role="img" aria-label="'+nome+' com '+n+' '+(n===1?'parte escondida':'partes escondidas')+'">'+n+'</span>'
 };
 const casas=range(25).map(i=>{
   const fechada=falta(i),coord=dpCoord(i),livre=fechada&&!won,escolhida=won&&i===t.pick;
   let classe='dp-livre',nome=mar?'Disparar em ':'Explorar ',icone=coord;
   if(!fechada){
     if(mar){
       const barco=d.visiveis[i]!=='agua',afundou=d.visiveis[i]==='afundou';
       classe=afundou?'dp-afundou':barco?'dp-atingido':'dp-agua';
       nome=afundou?'Navio afundado em ':barco?'Navio atingido em ':'Água em ';
       icone=dpIcon(afundou?'acerto':barco?'navio':'agua');
     }else{
       const perigo=d.visiveis[i]===-1,n=d.visiveis[i];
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
 h=t.reveal?'Memorize os animais':'Encontre um par';sub='A jogada já vale 1 estrela. Forme um par para ganhar mais 2.';
 html='<div class="choices animals">'+t.hidden.map((v,i)=>choice('pair',i,'<span class="jumbo">'+(t.picks.includes(i)||t.reveal||won?figuraAnimal(v,i):'?')+'</span>','Carta '+(i+1),t.reveal||t.picks.includes(i),t.picks.includes(i))).join('')+'</div>'+ (t.reveal?btn('flip','Virar as cartas','resume','theme'):'')
 }
 return '<section class="panel challenge cena-'+g+' '+(animate?'animada ':'')+(won?'resolved':'')+(animate&&g===0?' charging':'')+'"><div class="stagehead"><h2>'+(won?e(t.title):h)+'</h2><p>'+(won?e(m.names[t.team])+' · +'+m.logs[t.idx].pts+(m.logs[t.idx].pts===1?' ponto':' pontos'):sub)+'</p></div>'+html+(won?'<div class="row center">'+''+'</div>':'')+'</section>'
}

const css=":host{--blue:#2753de;--ink:#132651;--muted:#526687;--line:#dfe6f3;--pale:#edf2ff;--bg:#f5f8ff;--ok:#087555;--bad:#ba2742;--sh:0 5px 15px #1d4f9b0d;--theme:#2753de}\n*{box-sizing:border-box}\nbody{margin:0;font:16px/1.45 Nunito,Arial,sans-serif;color:var(--ink);background:var(--bg)}\nbutton,input,select,textarea{font:inherit;color:inherit}\nbutton{border:0;padding:0;background:none;cursor:pointer;touch-action:manipulation}\nbutton:disabled{cursor:default;opacity:.52}\nbutton:not(:disabled),summary{transition:background .16s,transform .16s,box-shadow .16s,color .16s}\nbutton:focus-visible,summary:focus-visible,input:focus-visible,select:focus-visible,textarea:focus-visible{outline:3px solid #009bff;outline-offset:3px}\nbutton:active:not(:disabled){transform:scale(.98)}\nh1,h2,h3,p{margin:0}\nh1,h2,h3,.heavy,.caption strong,.logo,.number{font-weight:800;-webkit-text-stroke:.026em;letter-spacing:-.032em;line-height:1.15}\nh1{font-size:clamp(25px,3vw,34px)}\nh2{font-size:clamp(21px,2.2vw,28px)}h3{font-size:20px}\nsvg{flex-shrink:0;vertical-align:middle}\np,li,.btn,td,th,strong,small,.qtxt,summary,.passage,.wrap{overflow-wrap:anywhere}\np+p{margin-top:9px}\n.shell{width:min(90%,1200px);margin:auto}\n.top,.row,.tools,nav,.logo,.btn,.navbtn,.sectionhead h2,.caption,.caption i,.heroacts,.dlghead,.steps,.inline{display:flex;align-items:center}\n.row,.tools,.inline,.steps{gap:10px}.row{flex-wrap:wrap}.between,.top,.dlghead,.caption{justify-content:space-between}\nheader{background:#fff;box-shadow:0 1px 0 #e5ecfa}\n.top{min-height:80px;gap:12px}\n.logo{gap:4px;font-size:29px;letter-spacing:-1.55px;color:#101f49;-webkit-text-stroke:.039em}\n.logo b{color:var(--blue)}\nnav{gap:11px}\n.btn{font-size:15px;font-weight:700;-webkit-text-stroke:.012em;justify-content:center;gap:8px;padding:0 17px;min-height:44px;border-radius:13px;background:#fff;border:1px solid #d8e1f2;color:#314870;line-height:1.25}\n.btn:hover:not(:disabled){background:#eff4ff;border-color:#bacdf5;color:#1746d5}\n.btn.square{width:43px;height:43px;min-height:43px;padding:0;border-radius:50%;flex-shrink:0}\n.tools .btn{background:#f4f7fe;color:#253d69;border-color:#e8eef8}\n.tools .btn:hover{background:#e6edff}\n.btn.navbtn,.btn.link{border:0;background:none}\n.btn.navbtn{font-size:16px;padding:0 19px;min-height:46px;gap:9px;color:#465777}\n.navbtn.on,.navbtn:hover:not(:disabled){background:#eaf0ff;color:#204ee2}\n.btn.link{color:var(--blue);padding:0 6px;min-height:39px}\n.btn.blue,.btn.theme,.btn.danger,.btn.green{background:var(--blue);border-color:transparent;color:#fff;box-shadow:0 3px 0 #1739ae}\n.btn.theme{background:var(--theme);box-shadow:inset 0 -3px #0002}\n.btn.danger{background:var(--bad);box-shadow:none}.btn.green{background:var(--ok);box-shadow:none}\n.btn:is(.blue,.danger,.green,.theme):hover:not(:disabled){filter:brightness(1.09);color:white;background:var(--blue);border-color:transparent}\n.btn.minor{padding:7px 12px;min-height:37px;font-size:14px;gap:6px;border-radius:10px}\n.btn.minor svg{width:18px}\nmain.shell{padding-top:28px;padding-bottom:40px}\n.art{width:100%;height:100%;display:block;overflow:hidden}\n.hero,.one{isolation:isolate;position:relative;overflow:hidden;border-radius:26px;box-shadow:0 8px 18px #0b38821a;background:#1557c6}\n.hero{aspect-ratio:3.48;min-height:285px;display:flex;align-items:center}\n.hero .art{position:absolute;inset:0;z-index:-2}\n.hero:before{content:'';position:absolute;inset:0;background:linear-gradient(90deg,#00266bad 0%,#013ca268 31%,#083d9400 56%);z-index:-1}\n.heroinfo{position:relative;margin-left:5.6%;padding-bottom:5px}\n.heroinfo h1{font-size:clamp(45px,5.03vw,68px);font-weight:900;color:#ffdf37;letter-spacing:-.045em;line-height:1.03;transform:rotate(-3deg) skewX(-6deg);transform-origin:left bottom;-webkit-text-stroke:.055em currentColor;text-shadow:0 .075em 0 #0c2a78,0 .118em .12em #071e6985,0 -.025em .02em #fff6a8}\n.heroinfo h1 span{display:block;color:white;font-size:1.05em;text-shadow:0 .07em 0 #0c2a78,0 .118em .12em #071e6985}\n.heroacts{margin-top:clamp(19px,2vw,27px);gap:14px}\n.btn.sun,.btn.glass{min-height:54px;padding:0 24px;border-radius:16px;font-size:18px;-webkit-text-stroke:.03em;letter-spacing:-.015em}\n.btn.sun,.btn.sun:hover:not(:disabled){color:#122759;background:linear-gradient(#ffe861,#ffce22);border:1px solid #fff294;box-shadow:0 4px 0 #e7a305,0 7px 12px #0622744d}\n.btn.glass,.btn.glass:hover:not(:disabled){color:#fff;background:#0b297ba8;border:1.5px solid #ffffffba;backdrop-filter:blur(6px);box-shadow:0 3px 0 #0828704a}\n.btn.sun svg,.btn.glass svg{width:23px;height:23px}\n.btn.glass:hover:not(:disabled),.btn.sun:hover:not(:disabled){filter:brightness(1.1);transform:translateY(-2px)}\n.sectionhead{margin:27px 0 15px}.sectionhead h2{font-size:27px;gap:11px}\n.sectionhead h2 svg{color:var(--blue);stroke-width:2.2}\n.shelf{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:24px}\n.gamecard{position:relative;min-width:0}\n.cardplay{width:100%;text-align:left;display:block;background:white;overflow:hidden;border-radius:21px;box-shadow:0 4px 13px #1637790d,0 1px 3px #16377912;outline:1px solid #14296a08;height:100%}\n.cover{aspect-ratio:1.93;overflow:hidden}\n.cover .art{transition:transform .35s}\n.cardplay:hover .art{transform:scale(1.043)}\n.cardplay:hover{box-shadow:0 10px 24px #16377920}\n.caption{padding:18px 19px;gap:8px}\n.caption strong,.caption small{display:block}\n.caption strong{font-size:clamp(18px,1.6vw,22px);letter-spacing:-.026em}\n.caption small,footer{font-size:15px;color:var(--muted);margin-top:5px}\n.caption i{justify-content:center;color:white;background:#2652e7;border-radius:50%;width:44px;height:44px;flex-shrink:0;box-shadow:0 3px 0 #1638b5}\n.float.btn{background:#fffffff2;color:#172e58;position:absolute;width:38px;height:38px;min-height:38px;right:13px;top:13px;border:0;box-shadow:0 3px 9px #07183930}\n.float svg{width:19px;stroke-width:2.5}\nfooter{padding:20px 0 0}\n.one{display:grid;grid-template-columns:1fr 1fr;background:var(--theme);color:white}\n.one>div{padding:35px}.one p{margin:18px 0}.one .art{min-height:280px}\n.panel,.resume,.empty{background:white;border-radius:20px;padding:24px;border:1px solid var(--line);box-shadow:var(--sh);margin:18px 0}\n.resume{margin:0 0 18px;padding:15px 19px}\n.empty{text-align:center;padding:60px 25px}\n.empty>svg{color:var(--blue);margin-bottom:14px}\n.empty p{color:var(--muted);margin:10px auto 20px;max-width:520px}\n.empty .btn{margin:0 auto}\n.muted,.note{color:var(--muted);font-size:15px}.note{padding:12px 15px;background:var(--pale);border-radius:12px}\ndialog{color:var(--ink);padding:0;border:0;background:white;width:min(670px,94vw);max-height:90vh;max-height:90dvh;border-radius:23px;box-shadow:0 14px 80px #091b4838;overscroll-behavior:contain}\ndialog::backdrop{background:#071c4b9e;backdrop-filter:blur(4px)}\nbody:has(dialog[open]){overflow:hidden}\n.dlghead{padding:17px 24px;position:sticky;top:0;background:#fff;border-bottom:1px solid var(--line);gap:10px;z-index:3}\n.dlghead h2{font-size:24px}.dlgbody{padding:22px 24px}\n.dlgbody p{margin-bottom:13px}\ndetails{background:#f5f8ff;padding:12px 15px;border-radius:12px;margin:8px 0}\nsummary{font-weight:700;cursor:pointer}\ndetails p,.guide li{margin:10px 0}\n.guide{padding-left:20px;margin:0 0 18px}\n#toast{position:fixed;bottom:25px;left:50%;transform:translate(-50%,15px);background:var(--ink);color:white;padding:14px 20px;z-index:45;opacity:0;pointer-events:none;box-shadow:var(--sh);max-width:92vw;border-radius:15px;transition:.2s;width:max-content}\n#toast.show{opacity:1;transform:translate(-50%,0)}\n.field{display:flex;flex-direction:column;gap:5px;font-size:14px;color:#32476e;font-weight:700;min-width:0}\n.field input:not([type=checkbox]),select,textarea,.searchbox{min-height:44px;font-size:16px;padding:9px 11px;border-radius:11px;border:1px solid #cdd9ee;background:#fff;color:var(--ink);width:100%;font-weight:400}\n.fields,.two,.three{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:13px;margin:13px 0}\n.three{grid-template-columns:repeat(3,minmax(0,1fr))}\n.actions{margin-top:20px;justify-content:flex-end}\n.actions .btn{padding:11px 16px}\n.wide{grid-column:1/-1}\n.check{display:flex;align-items:center;gap:8px;font-size:15px;cursor:pointer}\n.check input{width:18px;height:18px;accent-color:var(--blue);flex-shrink:0}\n.skilllist{max-height:160px;overflow:auto;display:grid;gap:9px;grid-template-columns:repeat(2,minmax(0,1fr));margin-top:12px}\n.hint{color:#91600c;background:#fff5d8;padding:12px;border-radius:12px;margin:9px 0;font-size:14px}\n.error{color:var(--bad);font-weight:700;margin-top:10px;font-size:15px}\n.error:empty{display:none}\n.filters{display:grid;grid-template-columns:2fr .8fr 1.3fr 1.3fr;gap:12px;margin:20px 0}\n.bankcount{padding:12px 0;border-bottom:1px solid var(--line)}\n.qrow,.picker button{display:flex;align-items:center;gap:15px;border-bottom:1px solid var(--line);padding:15px 0}\n.qrow>button:not(.square){text-align:left;flex:1;min-width:0}\n.qrow input{width:20px;height:20px;accent-color:var(--blue);flex-shrink:0}\n.qrow b{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}\n.qrow small{color:var(--blue);font-weight:700;display:block;margin-bottom:4px}\n.qrow button:hover,.picker button:hover{color:var(--blue)}\n.pager{margin-top:18px}.picker button{text-align:left;width:100%;padding:9px 0}\n.picker b{flex:1}.picker svg.art{width:110px;height:58px;border-radius:10px}.stack{display:grid;gap:12px}\n\n.playingname{font-weight:700;font-size:19px;color:#314777;letter-spacing:-.03em}\nmain.playing{max-width:1080px;padding-top:20px}\n.scores{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(157px,100%),1fr));gap:9px}\n.score{border:1px solid var(--line);border-radius:14px;display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:4px;padding:12px 16px;background:#fff}\n.score.active{outline:2px solid var(--c);outline-offset:-2px;box-shadow:0 4px 13px #134aa01a}\n.team{font-weight:700;color:var(--c);overflow-wrap:anywhere}\n.team i{display:inline-block;background:var(--c);border-radius:50%;height:11px;width:11px;margin-right:7px}\n.score b{font-size:20px;font-weight:700;white-space:nowrap}\n.score small{font-size:13px;color:var(--muted)}\n.turnrow{padding:16px 0}.turnrow b{font-size:19px}\n.pill,.tag,.clock{padding:6px 12px;font-weight:700;display:inline-flex;align-items:center;gap:6px;border-radius:12px;line-height:1.35;font-size:14px;background:#e7efff;color:#2147bb;overflow-wrap:anywhere}\n.pill{background:var(--theme);color:white}\n.clock{background:#fff1ce;color:#815200;font-size:17px}\n.clock.urgent{background:#ffe3e5;color:#a51a37}\n.board{background:#fff;border-radius:22px;box-shadow:var(--sh);overflow:hidden;padding-bottom:8px}\n.boardhero{isolation:isolate;position:relative;min-height:149px;display:flex;align-items:center;color:white;background:var(--theme);overflow:hidden;padding:25px 34px}\n.boardhero .art{position:absolute;right:0;top:0;width:48%;height:100%;z-index:-2}\n.boardhero .a0{width:65%}\n.boardhero:before{content:'';position:absolute;inset:0;background:linear-gradient(90deg,var(--theme) 0 53%,transparent 77%);z-index:-1}\n.boardhero h1{font-size:clamp(24px,3.1vw,36px);margin-bottom:6px}\n.boardhero>div{width:58%;font-weight:700}\n.gridnums{display:grid;grid-template-columns:repeat(var(--cols),minmax(0,1fr));gap:14px;padding:28px;max-width:970px;margin:auto}\n.number{height:clamp(62px,7.6vw,94px);width:100%;background:linear-gradient(#ffffff30,transparent),var(--theme);color:white;border-radius:18px;font-size:clamp(24px,2.5vw,34px);box-shadow:inset 0 -5px 0 #04154335,0 4px 5px #162e6712;text-shadow:0 2px #1223573b;display:flex;align-items:center;justify-content:center;gap:3px;position:relative}\n.number:after{position:absolute;inset:6px;border:1px solid #ffffff36;border-radius:13px;content:''}\n.number:not(:disabled):hover{transform:translateY(-3px);filter:brightness(1.12)}\n.number.used{background:#e5edfc;color:#647696;text-shadow:none;box-shadow:none}\n.boardfoot{padding:8px 3px;color:var(--muted);font-size:14px}\n.tracks{padding:9px 16px;background:white;border:1px solid var(--line);border-radius:16px;margin-top:12px}\n.lane{display:grid;grid-template-columns:minmax(72px,18%) 1fr 28px;gap:14px;align-items:center;font-size:15px;padding:4px 0}\n.road{height:28px;border-radius:8px;background:repeating-linear-gradient(90deg,#c7ddf6 0 2px,#e8f3ff 2px var(--step));position:relative;border-right:4px dashed #315080}\n.road span{position:absolute;left:var(--x);top:53%;font-size:25px;transform:translate(-50%,-50%) scaleX(-1)}\n.kart .road{background-color:#e2e9f8}\n.panel.question,.panel.challenge{margin-top:0;padding:clamp(17px,2.8vw,34px);border-radius:22px}\n.question .qmeta{font-size:16px;margin-bottom:14px;color:var(--theme)}\n.passage{background:#f8faff;border-radius:12px;padding:16px 20px;border-left:4px solid #b5c9fb;font-size:19px;white-space:pre-line;margin:10px 0;line-height:1.5}\n.qtxt{font-size:clamp(21px,1.95vw,27px);font-weight:700;line-height:1.32;margin:19px 0;letter-spacing:-.014em;white-space:pre-line}\n.figs{display:flex;align-items:flex-start;flex-wrap:wrap;justify-content:center;gap:12px;margin:14px auto}\n.fig{position:relative;cursor:zoom-in;display:block;max-width:100%;margin:auto}\n.fig img{display:block;max-width:100%;max-height:330px;object-fit:contain;margin:auto}\n.fig svg{position:absolute;right:4px;bottom:4px;background:#fff;border:1px solid var(--line);border-radius:8px;width:34px;height:34px;padding:6px;box-shadow:var(--sh)}\n.fig img.expanded{max-height:unset;width:100%}\ndialog.zoomdlg{width:min(1200px,96vw)}.zoomed{display:block;margin:auto;max-width:100%;width:auto;max-height:80vh}\ndialog.preview{width:min(850px,94vw)}\n.opts{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:13px}\n.alternative{border-radius:15px;border:2px solid #dce5f6;display:flex;flex-direction:column;overflow:hidden;min-height:68px}\n.alternative:has(button:focus-visible){outline:3px solid #3189f9}\n.alt{display:flex;flex:1;gap:13px;align-items:center;padding:14px;text-align:left;font-size:19px;line-height:1.35;white-space:pre-line}\n.alt:disabled,.choice:disabled{opacity:1}\n.alt b{width:37px;height:37px;border-radius:11px;background:#eef3ff;color:#224bd3;display:grid;place-items:center;flex-shrink:0;font-size:18px}\n.alt span{flex:1;min-width:0;overflow-wrap:anywhere}\n.alternative:has(.alt:not(:disabled):hover),.alternative.picked{border-color:#2554de;background:#f1f5ff}\n.picked .alt b{color:#fff;background:#2554de}\n.correct{border-color:#14976e;background:#eafbf5;color:#08563e}\n.correct b{background:#087c57;color:white}\n.wrong{border-color:#dd4a62;background:#fff0f3;color:#ac1538}\n.wrong b{background:#bd2e4b;color:white}\n.alternative .fig img{max-height:160px;margin:0 auto 10px}\n.qactions{padding-top:21px}.qactions .btn,.challenge .btn{padding:14px 22px;font-size:17px}\n.large .alt,.large .passage{font-size:24px}.large .qtxt{font-size:30px}\n.feedback{padding:17px 20px;border-radius:14px;margin-top:18px;font-size:17px;white-space:pre-line}\n.feedback h3{margin-bottom:8px}.feedback p{margin:3px 0}\n.right{background:#e1f8f0;color:#07583e}\n.miss{background:#fff1dc;color:#814400}\n.challenge{text-align:center}\n.stagehead{margin-bottom:17px}.stagehead h2{color:var(--theme)}\n.stagehead p{font-size:17px;max-width:630px;margin:8px auto 0}\n.resolved .stagehead p{font-weight:700;font-size:20px}\n.resolved>.row{margin-top:18px}\n.choices{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:24px auto;max-width:720px}\n.choice{background:linear-gradient(145deg,#edf3ff,#fff);border:2px solid #dae4f9;border-radius:20px;padding:12px 8px;color:var(--theme)}\n.choice:not(:disabled):hover,.choice.wonpick{border-color:var(--theme);background:#fff8d8;transform:translateY(-4px);box-shadow:0 5px 0 var(--theme)}\n.choice svg{width:100%;max-width:155px}\n.choice b{display:block;font-size:17px}\n.gifts{grid-template-columns:repeat(4,minmax(0,1fr))}\n.jumbo,.rocket{font-size:clamp(36px,6vw,72px);display:block}\n.launch{background:radial-gradient(circle at 5% 5%,#5432c5,#181447);padding:15px 8% 30px;margin:14px 0 24px;border-radius:17px}\n.meter{display:flex;border-radius:10px;color:white;background:#ac68ff;font-size:19px;font-weight:700;position:relative;margin:12px auto}\n.meter div{width:20%;padding:12px 0}.meter div:nth-child(even){background:#2373de}.meter div:nth-child(3){background:#ffda46;color:#654d00}\n#needle{position:absolute;background:#fff;box-shadow:0 2px 5px #142473a8;top:-7px;bottom:-7px;left:0;transform:translateX(-50%);width:8px;border-radius:6px;animation:scan 1.4s linear infinite alternate}\n@keyframes scan{to{left:100%}}.fly{animation:lift .85s ease-in-out}\n@keyframes lift{50%{transform:translate(55px,-55px)}}\n.center{justify-content:center}.challenge>.btn{margin:auto}\n.confetti{position:fixed;pointer-events:none;inset:0;z-index:5;overflow:hidden}\n.confetti i{width:9px;height:17px;position:absolute;top:-20px;animation:fall 1.7s linear forwards}\n@keyframes fall{to{transform:translate(32px,106vh) rotate(580deg)}}\n.reporthead{display:flex;align-items:center;justify-content:space-between;gap:20px;padding:28px;border-radius:22px;color:white;background:linear-gradient(115deg,#153994,#275aff);margin-top:20px}\n.reporthead h1{margin:9px 0}.reporthead svg{color:#ffe15c}\n.reporthead>div+div{text-align:center;flex-shrink:0}\n.reporthead>div+div b{font-size:40px;display:block;line-height:1.15}\n.report h2{margin-bottom:14px}\ntable{width:100%;border-collapse:collapse;text-align:left;margin:10px 0}\ntd,th{padding:12px 8px;border-bottom:1px solid var(--line)}\nth{background:#f0f5ff;color:#425778;font-size:14px}\n.skillrow{display:grid;grid-template-columns:1.3fr 1fr auto;align-items:center;gap:18px;padding:12px 0;border-bottom:1px solid var(--line)}\n.skillrow small{display:block;color:var(--muted)}\n.progress{height:10px;border-radius:10px;background:#e9eef7;overflow:hidden}\n.progress i{display:block;height:100%;border-radius:10px}\n.hist{padding:18px 0;border-bottom:1px solid var(--line)}\n.hist:first-child{padding-top:0}.hist:last-child{padding-bottom:0;border-bottom:none}\n\n.heroinfo h1{letter-spacing:-.022em;-webkit-text-stroke:.043em currentColor}\n@media(max-width:1080px){\n .shell{width:93%}.top{min-height:72px}.logo{font-size:26px}.logo svg{width:39px}\n nav{gap:4px}.btn.navbtn{font-size:15px;padding:0 13px}\n .shelf{gap:17px}.caption{padding:14px 13px}.caption i{width:38px;height:38px}.caption small{font-size:14px}\n .heroinfo{margin-left:4.6%}.btn.sun,.btn.glass{padding:0 18px;font-size:16px;min-height:48px}.heroacts{gap:11px}\n .sectionhead{margin:20px 0 13px}\n .boardhero .a0{width:79%}.playingname{font-size:17px}\n}\n@media(max-width:900px){\n .top{flex-wrap:wrap;gap:0;padding-top:10px}\n nav{order:3;width:100%;justify-content:center;gap:10px;padding:9px 0}.btn.navbtn{min-height:41px;padding:0 15px}\n .tools{padding-bottom:3px;gap:7px}.top:has(.playingname){padding-bottom:10px}\n .hero{min-height:245px}.heroinfo h1{font-size:5.35vw}\n .btn.sun,.btn.glass{padding:0 14px;min-height:44px;font-size:15px;border-radius:13px}\n .btn.sun svg,.btn.glass svg{width:18px;height:18px}\n .shelf{grid-template-columns:repeat(2,minmax(0,1fr))}\n .caption strong{font-size:19px}.caption{padding:15px}\n main.shell{padding-top:18px}\n .panel{padding:18px}.filters{grid-template-columns:repeat(2,minmax(0,1fr))}\n .one{grid-template-columns:1fr}.one .art{min-height:0;max-height:280px}\n .one>div{padding:22px 22px 28px}\n .gridnums{gap:11px;padding:20px}\n .playingname{display:none}\n .opts{grid-template-columns:1fr}\n .alt{font-size:18px;padding:11px}.alternative{min-height:54px}\n .reporthead{padding:20px}.reporthead>div+div b{font-size:32px}\n}\n@media(max-width:680px){\n .shell{width:92%}\n .logo{font-size:24px}.logo svg{width:36px;height:37px}\n .tools .square,.dlghead .square{width:38px;height:38px;min-height:38px}\n .btn.navbtn{font-size:14px;padding:0 9px;gap:6px}.btn.navbtn svg{width:17px}\n nav{gap:3px;justify-content:space-between}\n .hero{min-height:0;aspect-ratio:1.89;border-radius:21px}\n .hero .art{width:140%;left:-34.8%;height:85%}\n .hero:before{background:linear-gradient(0deg,#0c318e 5%,#1347b600 42%),linear-gradient(90deg,#073591 0,#0744ad99 39%,transparent 60%)}\n .heroinfo{position:absolute;inset:0;margin:0;display:flex;flex-direction:column;justify-content:center;padding:0 4.4% 15%}\n .heroinfo h1{font-size:6.25vw;letter-spacing:-.033em;line-height:1.1;text-shadow:0 .09em 0 #0d3181,0 2px 7px #082970}\n .heroinfo h1 span{font-size:1.25em}\n .heroacts{position:absolute;bottom:9%;left:4.4%;margin:0;gap:9px}\n .heroacts .btn{padding:0 16px;font-size:15px;min-height:42px}\n .sectionhead h2{font-size:23px;gap:8px}.sectionhead h2 svg{width:25px}\n .sectionhead{margin:14px 0 8px}.sectionhead .btn.link{font-size:14px;padding:0}\n .shelf{gap:14px}\n .caption{padding:13px}.caption strong{font-size:17px}\n .caption small{font-size:13px}.caption i{width:32px;height:32px}.caption i svg{width:18px}\n .btn.float{top:10px;right:10px;min-height:34px;height:34px;width:34px}\n .playname{display:none}.tools .btn.pause{font-size:0;gap:0;padding:0 10px}\n .top:has(.playingname) .logo{font-size:21px}.top:has(.playingname) .logo svg{width:31px}\n .btn{font-size:14px;padding:0 12px;gap:6px}\n .row{gap:8px}.dlghead,.dlgbody{padding:15px 16px}\n .dlghead h2{font-size:21px}.three{grid-template-columns:1fr 1fr}.three>:last-child{grid-column:1/-1}\n .field{font-size:13px}.field input:not([type=checkbox]),select,textarea{font-size:15px;padding:9px 7px}\n .two,.fields,.three,.filters{gap:10px}\n .skilllist{grid-template-columns:1fr}.qrow{gap:7px;font-size:15px}.qrow input{margin:0 5px 0 0}\n .scores{grid-template-columns:1fr 1fr;gap:8px}.score{padding:9px 11px;font-size:14px}.score b{font-size:16px}.score small{font-size:12px}\n .turnrow{padding:13px 0}.turnrow b{font-size:16px}\n .boardhero{padding:18px;min-height:120px}.boardhero p{font-size:14px}.boardhero .a0{width:105%}\n .gridnums{grid-template-columns:repeat(min(4,var(--cols)),minmax(0,1fr));padding:15px;gap:9px}\n .number{height:58px;font-size:22px;border-radius:12px}.number:after{border-radius:9px}\n .tracks{padding:8px 10px}.lane{font-size:13px;grid-template-columns:minmax(64px,23%) 1fr 14px}.road span{font-size:21px}\n .panel,.panel.question,.panel.challenge{padding:15px}\n .qtxt{font-size:20px;margin:14px 0}.passage{padding:13px;font-size:17px}\n .opts{gap:9px}.alt{font-size:17px;gap:9px;padding:10px}.alt b{font-size:16px;height:30px;width:30px}\n .qactions{padding-top:14px}.qactions .btn{width:100%}.feedback{font-size:16px;padding:14px}\n .choices{gap:8px;margin:16px auto}.gifts{grid-template-columns:repeat(2,minmax(0,1fr));max-width:330px}.gifts svg{max-width:110px}\n .choice{padding:9px 4px;border-radius:13px}.choice b{font-size:14px}\n .reporthead{display:block}.reporthead>div+div{text-align:left;margin-top:18px}\n .reporthead>div+div b{font-size:26px}\n .skillrow{grid-template-columns:1fr auto;gap:8px;font-size:14px}.progress{grid-row:2;grid-column:1/-1;height:7px}\n td,th{padding:9px 5px;font-size:14px}.reporthead>div{overflow-wrap:anywhere}\n .challenge>.stagehead p{font-size:15px}\n}\n@media(max-width:530px){\n .shelf{grid-template-columns:1fr;gap:18px}.caption strong{font-size:20px}.caption small{font-size:15px}.caption i{width:41px;height:41px}.caption{padding:16px}\n .hero{aspect-ratio:1.58}\n .hero .art{height:80%;width:149%;left:-42%}\n .heroinfo{padding-bottom:21%}.heroinfo h1{font-size:6.62vw}\n .heroacts{justify-content:space-between;gap:10px;bottom:8%;right:4.4%}.heroacts .btn{font-size:15px;padding:0 6px;flex:1}\n nav{justify-content:space-around}\n .btn.navbtn{font-size:13px;padding:0 7px}\n .btn.navbtn svg{width:16px}.btn.navbtn{gap:5px}\n .sectionhead h2{font-size:22px}\n .note{font-size:14px}\n .filters .field:first-child,.filters .field:last-child{grid-column:1/-1}\n .actions .btn{flex:1 1 auto}.tools{gap:5px}\n .boardhero{min-height:105px;padding:14px}.boardhero p{font-size:13px}\n .boardhero h1{font-size:21px}.boardhero .a0{width:122%}\n}\n@media(max-width:390px){\n .btn.navbtn{font-size:12.5px;padding:0 6px;gap:4px}.top:has(.playingname) .logo span{display:none}\n .heroacts .btn{min-height:40px;font-size:14px}\n .qrow>.square{width:36px;height:36px;min-height:36px}\n .dlghead,.dlgbody{padding:13px}\n .heroacts{gap:8px}\n}\n@media(max-width:365px){\n .btn.navbtn svg{display:none}.btn.navbtn{font-size:13px}.heroacts .btn{font-size:13px}\n .field{font-size:12px}.team i{display:none}\n}\n@media(prefers-reduced-motion:reduce){*,*::before,*::after{transition:none!important;animation:none!important;scroll-behavior:auto!important}#needle{left:50%}}\n@media print{\n @page{size:A4;margin:14mm}\n body{background:#fff;color:#111;font-size:11pt;-webkit-print-color-adjust:exact;print-color-adjust:exact}\n header,.noprint,#toast,.confetti,dialog{display:none!important}\n main.shell{width:100%;max-width:none;padding:0}\n .reporthead{margin-top:0;padding:12pt}\n .reporthead h1{font-size:22pt}.panel{box-shadow:none;border:0;padding:0}\n tr,.skillrow,details,.reporthead,h2{break-inside:avoid}\n h2{break-after:avoid;font-size:15pt}.skillrow{padding:6px}\n .report:before{content:\"AfirmePlay  •  Relatório dos Jogos do Conhecimento\";display:block;margin-bottom:10pt;font-weight:700}\n}\n.fig{padding-bottom:4px}.fig:has(img){padding-right:39px}\n.fig svg{bottom:50%;transform:translateY(50%)}\n@media(max-width:530px){\n .fig:has(img){padding:0 0 36px}.fig svg{bottom:1px;transform:none;width:31px;height:31px}\n}\n@media(min-width:366px) and (max-width:390px){\n .top:has(.playingname) .logo span{display:block}.top:has(.playingname) .logo{font-size:19px}\n}\n@media(prefers-reduced-motion:no-preference){\n .charging .stagehead,.charging>.row{animation:celebracao .85s both}\n @keyframes celebracao{0%,65%{opacity:0;transform:translateY(5px)}100%{opacity:1;transform:none}}\n}\n.boardhero .art.a0{width:auto;max-width:125%;aspect-ratio:3.7}\n@media(min-width:681px){.scores.many{grid-template-columns:repeat(4,minmax(0,1fr))}.number{gap:9px}.number svg{opacity:.94}.gridnums.lots{grid-template-columns:repeat(10,minmax(0,1fr));gap:10px;padding:19px;max-width:1070px}.lots .number{height:clamp(56px,8.3vh,80px);font-size:25px;gap:5px}.lots .number svg{width:20px}}\n@media(min-width:681px) and (max-width:920px){\n .lots .number svg{display:none}.lots .number{border-radius:13px}.lots .number:after{border-radius:9px;inset:4px}\n .score{padding:8px}.boardhero .art.a0{max-width:85%}\n}\n@media(min-width:900px) and (max-height:850px){\n header:has(.playingname) .top{min-height:62px}\n main.playing{padding-top:13px;padding-bottom:14px}\n .boardhero{min-height:115px;padding:15px 26px}.boardhero h1{font-size:29px}\n .boardhero .art.a0{width:47%;aspect-ratio:auto}\n .boardfoot{padding:3px}\n .score{padding:8px 14px}.turnrow{padding:10px 0}.scores{gap:6px}\n .panel.challenge{padding:15px 24px}.stagehead{margin-bottom:10px}\n}\n@media(max-width:680px){\n .boardhero .art.a0{width:120%}\n .number{gap:5px}.number svg{width:18px}\n}\n@media(max-width:390px){.number{font-size:20px;gap:4px}.number svg{width:15px}}\n@media(max-width:350px){.number svg{display:none}}\n\n:host{--blue:#743cce;--ink:#14203b;--muted:#56627e;--bg:#faf9fd;--line:#e1d9ef;--pale:#f3edff;}\nheader{background:linear-gradient(110deg,#dcc3f2 0%,#efe4fa 55%,#f7f1ff 100%);box-shadow:0 1px 0 #e1d9ef}\n.marca-afirme{display:block;width:126px;height:auto}\n.navbtn.on,.navbtn:hover:not(:disabled){color:#582498;background:#fff;box-shadow:0 3px 8px #4418860c}\n.btn.blue{box-shadow:0 3px 0 #512499}\n.tools .btn{background:#ffffffbb;border-color:#e1d9ef;color:#592ba1}\n.btn.link{color:#6034ad}\n.av-alertas{max-height:180px;overflow:auto;background:#fff7dc;border-radius:10px;padding:14px;margin:10px 0;font-size:15px}\n.av-alertas ul{padding-left:22px;margin:4px 0}\n.av-local{display:inline-flex;text-decoration:none}\n@media(max-width:900px){.marca-afirme{width:100px}}\n@media(max-width:570px){.marca-afirme{width:91px}}\n@media(max-width:390px){.marca-afirme{width:76px}}\n\n/* Barra de navegação e catálogo. Imagens e sons residem no próprio arquivo. */\n:host{--bg:#f7f6fd;--ink:#191939;--sh:0 5px 17px #2917640a,0 1px 3px #3315650a}\nheader{background:linear-gradient(100deg,#f1e7ff,#fff 50%,#f8f3ff);box-shadow:0 1px 0 #5940b91a}\nheader .top{min-height:74px}\nheader .marca-afirme{width:116px}\nheader .btn.navbtn.on{background:#6b35c7;color:white;box-shadow:0 3px 5px #57239b25}\nheader .tools .btn{border-color:#e5def8;background:white}\nheader .tools .btn:hover{color:#6a31c6;background:#f0e7ff}\n.home .hero{border-radius:23px}\n.home .sectionhead h2{font-size:clamp(21px,2.3vw,27px)}\n.home .newhead h2 svg{color:#ffae00;filter:drop-shadow(0 1px 0 #db7806)}\n.home .shelf-new{grid-template-columns:repeat(4,minmax(0,1fr));gap:18px}\n.home .shelf-new .cover{aspect-ratio:1.57}\n.shelf-new .caption{gap:6px;padding:15px 14px 17px}\n.shelf-new .caption strong{font-size:clamp(17px,1.55vw,21px)}\n.shelf-new .caption small{font-size:14px}\n.shelf-new .caption i{width:35px;height:35px}\n.gamecard .caption i{background:var(--gcor);box-shadow:0 3px 0 color-mix(in srgb,var(--gcor),black 26%)}\n.gamecard .caption i svg{width:52%}\n.gamecard{transition:transform .2s}\n.gamecard:hover{transform:translateY(-3px)}\n.cardplay{display:flex;flex-direction:column}\n.cardplay .caption,.cardplay .cover{width:100%}\n.cardplay .caption{flex:1}\n.shelf .float.btn{color:#262441;top:11px;right:11px}\n.mix-som{display:inline-flex;align-items:center;gap:10px;font-size:14px;font-weight:700;color:#5b369d;background:#f2ecfe;border-radius:14px;padding:9px 13px}\n.mix-som input{width:110px;min-width:50px;accent-color:#743cce;cursor:pointer;min-height:22px;padding:0;margin:0}\n.mix-som output{font-variant-numeric:tabular-nums;min-width:41px;text-align:right}\n.dlgbody>.mix-som{margin-bottom:14px;width:100%}\n.dlgbody>.mix-som input{flex:1;width:auto}\nmain.playing{max-width:1180px;width:min(94%,1180px);padding-top:16px}\n.playing .score{min-width:0;gap:5px;padding:9px 14px;border-radius:12px}\n.playing .score.active{background:color-mix(in srgb,var(--c) 6%,white)}\n.playing .score .team{min-width:0}\n.playing .turnrow{padding:11px 0}\n.playing .turnrow b{font-size:17px}\n.playing .question{max-width:1050px;margin:auto}\n.playing .qmeta strong{font-size:15px}\n.board-v2{display:grid;grid-template-columns:minmax(0,1.09fr) minmax(0,1fr);padding:0;isolation:isolate;border:1px solid #e6e1f3}\n.ilustra-jogo{min-height:clamp(295px,39vh,390px);position:relative;overflow:hidden;background:var(--theme);isolation:isolate;display:flex;align-items:end}\n.ilustra-jogo .art{position:absolute;inset:0;z-index:-2;height:100%;width:100%}\n.ilustra-jogo .art.a0{width:auto;height:100%;aspect-ratio:3.7;max-width:none;left:73%;transform:translateX(-73%)}\n.ilustra-jogo:after{position:absolute;content:\"\";inset:0;background:linear-gradient(0deg,#070631ef,transparent 45%);z-index:-1}\n.ilustra-jogo>div{padding:26px;color:#fff;text-shadow:0 1px 5px #000a}\n.ilustra-jogo strong{display:block;font-size:clamp(25px,2.4vw,35px);line-height:1.14;-webkit-text-stroke:.022em;letter-spacing:-.035em}\n.ilustra-jogo span{display:block;font-weight:700;font-size:16px;margin-top:4px}\n.numeracao{padding:24px 17px;display:flex;justify-content:center;align-items:center;flex-direction:column;text-align:center}\n.numeracao h1{font-size:clamp(21px,2.05vw,27px);color:var(--theme)}\n.numeracao p{font-size:15px;font-weight:600;margin:6px 0 16px;color:var(--muted)}\n.board-v2 .gridnums{width:100%;gap:8px;padding:0;justify-content:center;grid-template-columns:repeat(var(--cols),minmax(0,54px));margin:0;max-width:none}\n.board-v2 .number{min-height:42px;height:44px;gap:2px;background:linear-gradient(#fff2,transparent 80%),var(--theme);font-size:18px;letter-spacing:normal;font-variant-numeric:tabular-nums;box-shadow:inset 0 -3px 0 #14062a30,0 2px 3px #281a490d;border-radius:12px}\n.board-v2 .number:after{border-radius:8px;inset:3px;border-color:#fff3}\n.board-v2 .number.used{opacity:1;color:#62677a;background:#f0f1f7;box-shadow:none;text-shadow:none;font-size:15px}\n.board-v2 .number.used:after{display:none}\n.board-v2 .number.used.done-ok{background:#dbf8ed;color:#087351}\n.board-v2 .number.used.done-no{background:#ffebee;color:#a8334d}\n.board-v2 .number.used svg{display:block;width:12px}\n.board-v2.corridas{display:block;overflow:hidden}\n.corridas .numeracao{padding:16px}\n.corridas .numeracao h1{font-size:20px}\n.corridas .numeracao p{display:none}\n.corridas .gridnums{margin-top:12px;grid-template-columns:repeat(min(10,var(--itens)),minmax(0,54px))}\n.playing .challenge{padding:18px 20px}\n.playing .stagehead{margin-bottom:13px}\n.playing .stagehead h2{font-size:clamp(22px,2.42vw,32px)}\n.playing .stagehead p{max-width:960px;margin:5px auto 0}\n.playing .challenge>.row.center{margin-top:15px}\n.playing .challenge>.row .theme{min-width:190px}\n.playing .challenge .choices{width:100%;max-width:1070px;gap:16px;padding:24px;margin:16px auto;border-radius:21px;background:radial-gradient(ellipse at 50% 120%,#09cfd1,#144286)}\n.playing .cena-1 .choices{background:radial-gradient(circle at 25% 30%,#ffffff33 0 2px,transparent 3px) 0 0/35px 35px,radial-gradient(ellipse at 50% 100%,#dc4061,#930c38)}\n.playing .cena-5 .choices{background:radial-gradient(ellipse at 50% 130%,#57ba70,#0e5b61)}\n.playing .choice{background:linear-gradient(160deg,#fffffffa,#ffffffde);border:2px solid #ffffffac;box-shadow:0 5px 0 #10124244;padding:18px 6px}\n.playing .choice b{font-size:18px}\n.playing .choice svg{max-width:240px;filter:drop-shadow(0 7px 4px #54270c25)}\n.playing .choice.wonpick,.playing .choice:not(:disabled):hover{background:#fff1c4;border-color:#ffdf69;box-shadow:0 5px 0 #df9715}\n.playing .animals .jumbo{font-size:clamp(55px,6.3vw,84px);line-height:1.15;height:1.22em;font-weight:bold}\n@media(prefers-reduced-motion:no-preference){\n .question .feedback.right{animation:ap-pop .37s ease-out}\n .challenge.animada .wonpick svg,.challenge.animada .wonpick .jumbo{animation:ap-hop .47s ease-out}\n .board-v2 .number:not(.used){animation:ap-pop .25s ease-out}\n .gridnums .number:nth-child(even){animation-delay:.02s}\n .challenge:not(.resolved) .choice:not(:disabled):hover svg{animation:ap-hop .53s ease-out}\n @keyframes ap-pop{from{opacity:.56;transform:translateY(4px) scale(.945)}to{opacity:1;transform:none}}\n @keyframes ap-hop{0%{transform:scale(.97)}40%{transform:scale(1.08) translateY(-5px) rotate(-4deg)}66%{transform:rotate(3deg)}100%{transform:none}}\n}\n@media(max-width:1070px){\n .home .shelf-new{gap:13px}.shelf-new .caption{padding:13px 11px}.shelf-new .caption small{font-size:13px}.shelf-new .caption i{width:29px;height:29px}\n .board-v2 .gridnums{gap:6px}\n .playing .choice{padding:12px 6px}\n}\n@media(max-width:920px){\n .home .shelf-new{grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}\n .shelf-new .caption strong{font-size:19px}.shelf-new .caption i{width:36px;height:36px}\n .ilustra-jogo>div{padding:19px}.board-v2 .gridnums.lots{grid-template-columns:repeat(6,minmax(0,52px))}\n .board-v2.corridas .gridnums{grid-template-columns:repeat(min(10,var(--itens)),minmax(0,52px))}\n}\n@media(max-width:760px){\n .board-v2{grid-template-columns:minmax(0,1fr)}.ilustra-jogo{min-height:0;aspect-ratio:2.18}.ilustra-jogo>div{padding:16px}\n .ilustra-jogo .art.a0{left:75%;transform:translateX(-75%)}\n .numeracao{padding:19px 12px}\n .ilustra-jogo strong{font-size:22px}.ilustra-jogo span{font-size:14px}\n .playing .challenge .choices{gap:10px;padding:14px}.playing .choice b{font-size:15px}\n .playing .challenge{padding:14px 12px}\n .playing .stagehead p{font-size:15px}\n .playing .challenge .gifts{grid-template-columns:repeat(2,minmax(0,1fr))}\n .playing .choice svg{max-width:170px}\n .playing .score{padding:8px 10px}\n header .marca-afirme{width:94px}\n .top .playingname{font-size:16px}\n}\n@media(max-width:600px){\n .home .shelf-new{gap:12px}.shelf-new .caption{padding:11px}.home .shelf-new .caption strong{font-size:16px}.shelf-new .caption i,.shelf-new .caption small{display:none}\n .home .shelf-new .gamecard .float{top:6px;right:6px;min-height:30px;height:30px;width:30px}\n .home .shelf-new .cover{aspect-ratio:1.36}\n .shelf-new .gamecard .cardplay{border-radius:16px}\n .shelf-new .cardplay .caption{justify-content:center;text-align:center}\n .home .mix-som{padding:4px 9px;gap:5px;font-size:12px}\n .home .mix-som input{width:65px}.mix-som output{min-width:35px}\n header .marca-afirme{width:84px}header .top{padding-top:6px}\n .playing .turnrow{gap:5px}.playing .turnrow b{font-size:15px}\n .board-v2 .number{font-size:16px;border-radius:10px;height:42px}\n .board-v2 .gridnums,.board-v2 .gridnums.lots,.board-v2.corridas .gridnums{grid-template-columns:repeat(min(6,var(--itens)),minmax(0,48px));gap:7px}\n .playing .challenge .choices{gap:7px;padding:10px;border-radius:16px}\n .playing .choice{border-radius:13px;padding:9px 3px}\n .playing .choice b{font-size:13px}\n .playing .animals .jumbo{font-size:clamp(38px,11vw,55px)}\n .playing .challenge .gifts .choice svg{max-width:142px}\n .playing .stagehead h2{font-size:22px}\n .playing .stagehead p{font-size:14.5px}\n .ilustra-jogo{aspect-ratio:1.98}.ilustra-jogo>div{padding:13px 16px}\n .ilustra-jogo:after{background:linear-gradient(0deg,#080727e8,transparent 60%)}\n .ilustra-jogo span{display:none}\n}\n@media(max-width:410px){\n .top:has(.playingname) .playingname{font-size:14px;max-width:100px;line-height:1.06;text-align:center}\n .top:has(.playingname) .marca-afirme{width:64px}\n .top:has(.playingname) .tools{gap:4px}.top:has(.playingname) .tools button{width:35px;height:37px;padding:0}\n .board-v2 .gridnums,.board-v2 .gridnums.lots,.board-v2.corridas .gridnums{grid-template-columns:repeat(min(5,var(--itens)),minmax(0,52px));gap:7px}\n}\n@media(max-width:355px){.top:has(.playingname) .marca-afirme{width:54px}.top:has(.playingname) .playingname{max-width:79px}.home .shelf-new .caption strong{font-size:14px}}\n@media(prefers-reduced-motion:reduce){.gamecard:hover,.cardplay:hover .art{transform:none}}\n.playing .animals .jumbo{display:flex;align-items:center;justify-content:center}\n.playing .animals .choice .saf-face{height:100%;width:auto;max-width:94%;overflow:visible}\n.playing .choice .sack{filter:drop-shadow(0 9px 5px #54173226)}\n.playing .cena-4 .choice svg{overflow:visible}\n.vc-track:first-child{margin:0}\n@media(prefers-reduced-motion:no-preference){\n .playing .animals .choice:disabled .saf-face{animation:girar-carta .28s ease-out both}\n @keyframes girar-carta{0%{transform:perspective(250px) rotateY(-80deg);opacity:.3}100%{transform:none;opacity:1}}\n .cena-1 .gifts{position:relative;isolation:isolate;overflow:hidden}\n .cena-1 .gifts:before{content:'';pointer-events:none;position:absolute;inset:-160px -25px 0;z-index:-1;background:radial-gradient(#fffb 0 1.3px,transparent 2.5px) 0 0/55px 80px,radial-gradient(#fff9 0 2px,transparent 2.5px) 0 0/90px 160px;animation:ap-neve 4.5s linear infinite}\n @keyframes ap-neve{to{transform:translateY(160px)}}\n}\n\n/* Filtros do acervo e da seleção antes de cada partida */\n.bank .filters{margin-bottom:12px}\n.matriz-filtros,.matriz-edicao{display:grid;gap:12px;align-items:end;grid-template-columns:minmax(0,1fr) minmax(0,1.72fr) auto}\n.matriz-edicao{grid-template-columns:repeat(2,minmax(0,1fr))}\n.matriz-filtros{margin-bottom:14px}\n.matriz-filtros .btn{min-height:44px}\n.matriz-info{font-size:14px;font-weight:700;line-height:1.45;color:#41399c;background:#f2f1ff;border-left:3px solid #7061e7;padding:8px 12px;border-radius:6px;margin:7px 0 10px;overflow-wrap:anywhere}\n#descritor,#fdesc,#fhab,.bank select{min-width:0;text-overflow:ellipsis}\n.setup .field:has(#descritor){margin-bottom:10px}\n.setup #sktitle,.report .skillrow strong{overflow-wrap:anywhere}\n.qmeta .tag,.preview .tag{max-width:100%}\n@media(max-width:680px){\n .matriz-filtros{grid-template-columns:minmax(0,1fr) auto;gap:10px}\n .matriz-filtros .field:nth-child(2){grid-row:2;grid-column:1/-1}\n .matriz-filtros .btn{padding:7px 12px}\n .matriz-info{font-size:13px}\n .matriz-edicao{grid-template-columns:1fr}\n}\n\n@media(min-width:550px) and (min-height:620px){\n .setup .actions{position:sticky;bottom:0;z-index:2;margin:14px -3px -12px;padding:11px 3px 12px;background:white;border-top:1px solid var(--line)}\n .setup{scroll-padding:85px 0}\n}\n@media(min-width:681px) and (max-height:860px){\n .setup .dlgbody{padding:14px 22px}\n .setup .dlghead{padding:12px 22px}\n .setup .note,.setup .hint{padding:9px 12px;margin:6px 0}\n .setup .fields,.setup .three{margin:8px 0}\n .setup .actions{margin-top:9px}\n}\n\n/* Pista, corredores, corrida e lançamento espacial */\n.vc-track{--vc-altura:clamp(73px,8.3vw,93px);--vc-placa:clamp(97px,14vw,167px);margin:10px 0 13px;background:linear-gradient(#253e6b,#13234a);border-radius:17px;overflow:hidden;box-shadow:0 6px 18px #171a4419;border:3px solid #223365;color:#fff;position:relative}\n.vc-track::before,.vc-track::after{content:'';height:5px;display:block;background:repeating-linear-gradient(111deg,#ff414e 0 23px,#fff3dd 23px 46px)}\n.vc-track.vc-varios{--vc-altura:clamp(56px,6.5vw,73px)}\n.vc-track.vc-muitos{--vc-altura:clamp(39px,4.5vw,50px)}\n.vc-gincana{border-color:#70412c;background:linear-gradient(#ffbd83,#e99372)}\n.vc-gincana .vc-nome strong,.vc-gincana .vc-pontos{color:#452337;text-shadow:none}.vc-gincana .vc-atleta{filter:drop-shadow(0 1px 1px #58214180)}\n.vc-gincana::before,.vc-gincana::after{background:#ffdfbb}\n.vc-faixa{display:grid;grid-template-columns:var(--vc-placa) 1fr 54px;gap:0;align-items:center;padding:2px;height:var(--vc-altura);position:relative;background:linear-gradient(#ffffff08,transparent,#0001)}\n.vc-faixa:not(:first-child){border-top:1.5px dashed #ffffff90}\n.vc-faixa::before{content:\"\";position:absolute;top:0;bottom:0;right:58px;width:16px;background:repeating-conic-gradient(#101a35 0 25%,#fff 0 50%) 0 0/16px 16px}\n.vc-faixa::after{content:\"\";position:absolute;top:50%;height:3px;left:var(--vc-placa);right:80px;background:repeating-linear-gradient(90deg,#fff5 0 39px,transparent 39px 65px)}\n.vc-gincana .vc-faixa::after{display:none}\n.vc-gincana .vc-faixa:not(:first-child){border-top:2px solid #ffebccbf}\n.vc-nome,.vc-pontos{display:flex;align-items:center;gap:7px;line-height:1.2;min-width:0}\n.vc-nome{padding:0 8px}\n.vc-nome strong{font-size:15px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}\n.vc-nome b,.vc-pontos{justify-content:center;font-size:16px;font-weight:700;border-radius:10px}\n.vc-nome b{display:flex;align-items:center;background:var(--vc-cor);border:1px solid #fffa;flex:0 0 28px;height:28px}\n.vc-pontos{font-size:19px;text-shadow:0 1px 2px #0009}\n.vc-trilho{height:100%;position:relative;margin-right:calc(1.63 * var(--vc-altura));z-index:1}\n.vc-gincana .vc-trilho{margin-right:calc(.95 * var(--vc-altura))}\n.vc-pos{height:100%;width:auto;aspect-ratio:336/192;position:absolute;top:0;left:var(--vc-chega)}\n.vc-gincana .vc-pos{aspect-ratio:1}\n.vc-kart,.vc-atleta{height:100%;width:100%;display:block;overflow:visible}\n.vc-avanca .vc-pos{animation:vc-andar .9s cubic-bezier(.24,.62,.32,1) both}\n.vc-avanca .vc-giro,.vc-acelera .vc-giro,.vc-freia .vc-giro{transform-origin:0 0;animation:vc-roda .17s linear 5}\n.vc-gincana .vc-avanca :is(.vc-pernaA,.vc-pernaB){transform-origin:52px 61px;animation:vc-corre .29s ease-in-out alternate 4}\n.vc-gincana .vc-avanca :is(.vc-bracoA,.vc-bracoB){transform-origin:57px 40px;animation:vc-braco .29s ease-in-out alternate 4}\n.vc-gincana .vc-avanca .vc-pernaB,.vc-gincana .vc-avanca .vc-bracoB{animation-name:vc-corre2}\n.vc-gincana .vc-avanca .vc-atleta{animation:vc-salta .29s ease-in-out 4}\n@keyframes vc-andar{from{left:var(--vc-parte)}}\n@keyframes vc-corre{from{transform:rotate(0)}to{transform:rotate(-72deg)}}\n@keyframes vc-corre2{from{transform:rotate(0)}to{transform:rotate(64deg)}}\n@keyframes vc-braco{to{transform:rotate(-70deg)}}\n@keyframes vc-salta{50%{transform:translateY(-3%)}}\n@keyframes vc-roda{to{transform:rotate(360deg)}}\n.vc-panorama{isolation:isolate;position:relative;overflow:hidden;height:clamp(200px,min(30vw,35vh),355px);border-radius:18px;background:linear-gradient(175deg,#4082ef 0%,#ffab9f 28%,#ffd893 48%,#f5da79 72%,#e98183)}\n.vc-fundo,.vc-chao,.vc-riscos{position:absolute;left:0;right:0;overflow:hidden}\n.vc-fundo{inset:0 0 40% 0}\n.vc-sol{position:absolute;top:8%;right:14%;height:86%;aspect-ratio:1;border-radius:50%;background:linear-gradient(#ffffda,#ffdf7b);box-shadow:0 0 75px 20px #ffe77d94}\n.vc-cidade{position:absolute;width:158%;height:91%;bottom:0;right:0;min-width:780px;transform:translateX(33%)}\n.vc-chao{top:60%;bottom:0;background:linear-gradient(#20203c,#42406d 62%,#292c57 86%)}\n.vc-chao:before,.vc-chao:after{position:absolute;content:\"\";left:0;right:0;top:-1px;height:9%;background:repeating-linear-gradient(110deg,#ec4560 0 40px,#fff3e9 40px 80px);border-bottom:3px solid #1d215f}\n.vc-chao:after{top:auto;bottom:0;height:6%;border:0;background:repeating-linear-gradient(90deg,#fff 0 115px,transparent 115px 200px);opacity:.8}\n.vc-riscos{inset:0;opacity:0}\n.vc-riscos i{height:2.5px;position:absolute;right:0;border-radius:50%;background:linear-gradient(90deg,#ffffff08,#ffd7a1,#fff);opacity:.68}\n.vc-carrinho{position:absolute;bottom:7%;left:50%;width:auto;aspect-ratio:336/192;height:80%;transform:translateX(-50%);display:flex;justify-content:center}\n.vc-carrinho .vc-kart{width:auto;height:100%;max-width:100%;position:relative;z-index:1;align-self:flex-end;max-height:100%;filter:drop-shadow(0 5px 6px #1d1c4533)}\n.vc-carrinho .vc-piloto{animation:vc-motor .16s ease-in-out infinite alternate}\n.vc-carrinho .vc-fumaca{position:absolute;bottom:19%;left:12%;opacity:0}\n.vc-fumaca i{position:absolute;width:40px;height:35px;background:#ddf3ff;border-radius:50%;box-shadow:-28px 2px 0 -4px #acd7f6,-36px -20px 0 -9px #c6deff;opacity:0}\n.vc-acelera .vc-fumaca,.vc-freia .vc-fumaca{opacity:1}\n.vc-acelera .vc-fumaca i,.vc-freia .vc-fumaca i{animation-name:vc-fumo;animation-duration:.75s;animation-timing-function:ease-out}\n.vc-acelera .vc-carrinho{animation:vc-arranque 1.6s cubic-bezier(.37,.14,.25,.89) both}\n.vc-acelera .vc-cidade{animation:vc-cidade 1.6s cubic-bezier(.65,.12,.16,.91) both}\n.vc-acelera .vc-giro{animation-duration:.12s;animation-iteration-count:13}\n.vc-acelera .vc-chao:after,.vc-acelera .vc-chao:before{animation:vc-chao 1.6s cubic-bezier(.66,.04,.13,.94) both}\n.vc-acelera .vc-riscos{animation:vc-raios 1.65s both}\n.vc-acelera .vc-riscos i{animation-name:vc-rapido;animation-duration:.31s;animation-iteration-count:8;animation-timing-function:linear}\n.vc-jet{position:absolute;right:88%;width:54%;top:53%;filter:drop-shadow(0 0 12px #66ffff);animation:vc-chama .1s infinite alternate}\n.vc-freia .vc-carrinho{animation:vc-susto .9s ease-in-out both}\n.vc-fim .vc-carrinho:has(+.vc-barreira){left:42%}\n.vc-freia .vc-giro{animation-iteration-count:3}\n.vc-barreira{position:absolute;bottom:10%;left:80%;z-index:2;width:min(15%,133px);height:42%;filter:drop-shadow(0 6px 3px #08133270)}\n.vc-barreira:before{position:absolute;content:\"\";inset:54% 14% 0;border:9px solid #fdfaee;border-bottom:0}\n.vc-barreira i{position:absolute;bottom:30%;height:36%;left:0;right:0;background:repeating-linear-gradient(120deg,#fff 0 18px,#ff4725 18px 36px);border-radius:4px;outline:3px solid #99242c}\n.vc-barreira b{position:absolute;left:50%;top:11%;width:42%;aspect-ratio:1;display:grid;place-items:center;background:#ffb302;transform:translate(-50%,-50%) rotate(12deg);font-size:clamp(15px,3vw,35px);border:3px solid #fff;border-radius:50%;line-height:1;color:#542212;box-shadow:0 1px 8px #f73}\n.vc-freia .vc-barreira{animation:vc-pare .7s ease-out both}\n@keyframes vc-motor{to{transform:translateY(-1.1px)}}\n@keyframes vc-fumo{0%{opacity:0;transform:scale(.12)}16%{opacity:.75}100%{opacity:0;transform:translate(-163px,-34px) scale(1.8)}}\n@keyframes vc-chama{to{transform:scaleX(1.1);opacity:.78}}\n@keyframes vc-arranque{0%{left:50%}12%{left:36%;transform:translateX(-50%) rotate(-3deg)}46%{left:63%;transform:translateX(-50%) rotate(-6deg)}70%{left:56%;transform:translateX(-50%) rotate(2deg)}100%{left:58%;transform:translateX(-50%) rotate(0)}}\n@keyframes vc-cidade{to{transform:translateX(0)}}\n@keyframes vc-chao{to{background-position:-3200px 0}}\n@keyframes vc-raios{0%,100%{opacity:0}24%,70%{opacity:1}}\n@keyframes vc-rapido{0%{transform:translateX(120%)}100%{transform:translateX(-115vw)}}\n@keyframes vc-pare{0%{transform:translateX(240%)}64%{transform:translateX(0)}75%{transform:rotate(5deg)}100%{transform:none}}\n@keyframes vc-susto{0%{left:38%}49%{left:48%;transform:translateX(-50%) rotate(7deg)}75%{left:40%;transform:translateX(-50%) rotate(-3deg)}100%{left:42%;transform:translateX(-50%)}}\n.vc-pistas{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;max-width:695px;margin:17px auto}\n.vc-op{display:flex;align-items:center;justify-content:center;gap:12px;min-height:55px;line-height:1.1;border-radius:14px;font-size:18px;font-weight:700;background:linear-gradient(#ec641b,#c8390e);color:#fff;box-shadow:inset 0 1px #ffd594,0 4px 0 #852800;transition:filter .15s,transform .15s}\n.vc-op svg{width:31px;color:#fff68a}\n.vc-op:not(:disabled):hover{filter:brightness(1.15);transform:translateY(-2px)}\n.vc-op:disabled{background:#eef1ff;box-shadow:0 3px 0 #e0e6f6;color:#45537a;opacity:1}\n.vc-op:disabled svg{color:inherit}\n.vc-op.vc-eu{background:#182e67;color:white;box-shadow:0 3px 0 #081431}\n.vc-missao{background:radial-gradient(ellipse at 78% 36%,#6f31ab 0%,transparent 42%),radial-gradient(ellipse at 20% 51%,#384fcb 0%,transparent 52%),linear-gradient(168deg,#080f46,#2b0d7a 65%,#15319c);padding-bottom:24px;border-radius:18px;overflow:hidden;margin:10px auto 18px}\n.vc-cosmos{height:clamp(211px,min(31vw,35vh),350px);position:relative;overflow:hidden}\n.vc-estrelas,.vc-planeta,.vc-satelite,.vc-areia,.vc-nave{position:absolute}\n.vc-estrelas{inset:0;display:block;width:100%;height:100%}\n.vc-planeta{width:min(36%,320px);height:74%;right:0;top:3%;filter:drop-shadow(0 3px 20px #eb8afd66)}\n.vc-satelite{left:9%;top:28%;width:min(14%,123px);aspect-ratio:1;border-radius:50%;box-shadow:0 0 27px #00f0ff82;background:radial-gradient(circle at 65% 26%,#9cffef 2%,#34cbe4 30%,#3470eb 67%,#362475 75%)}\n.vc-satelite:before{position:absolute;content:\"\";background:#0985af66;top:32%;left:17%;width:21%;aspect-ratio:1;border-radius:50%;box-shadow:1px 2px #64c6f7,35px 17px 0 4px #1859a744,13px 34px 0 -4px #1859a744}\n.vc-areia{bottom:-35%;height:46%;width:150%;left:-25%;box-shadow:0 -4px 28px #42ffff60;border-radius:50% 50% 0 0;background:linear-gradient(#aeedff,#456cec 18%,#182684 34%)}\n.vc-nave{height:96%;width:auto;aspect-ratio:220/338;bottom:0;left:50%;transform:translateX(-50%)}\n.vc-foguete{display:block;width:100%;height:100%;overflow:visible;filter:drop-shadow(0 4px 8px #0c114f80)}\n.vc-queima{transform-origin:110px 224px;filter:drop-shadow(0 4px 9px #ff9e35);animation:vc-fogo .13s alternate infinite}\n.vc-missao:not(.vc-voo) .vc-nave{animation:vc-flutua 2.75s ease-in-out infinite alternate}\n.vc-voo .vc-nave{bottom:6%;left:56%;transform:translateX(-50%) rotate(31deg) scale(.9)}\n.vc-voo .vc-queima{animation-name:vc-ignicao;animation-duration:.09s}\n.vc-decolar .vc-nave{animation:vc-orbita 1.8s cubic-bezier(.45,.1,.21,1) both}\n.vc-decolar .vc-estrelas{animation:vc-trilha 1.6s ease-out both}\n.vc-decolar .vc-planeta,.vc-decolar .vc-satelite{animation:vc-desce 1.55s ease-in-out both}\n.vc-decolar .vc-areia{animation:vc-horizonte 1.4s ease-in-out both}\n@keyframes vc-fogo{from{transform:scaleY(.5)}to{transform:scaleY(.7)}}\n@keyframes vc-ignicao{from{transform:scaleY(.89)}to{transform:scaleY(1.13)}}\n@keyframes vc-flutua{to{transform:translate(-50%,-3%)}}\n@keyframes vc-orbita{0%{left:50%;bottom:0;transform:translateX(-50%)}14%{left:50%;bottom:-8%;transform:translateX(-50%) scale(1.07)}51%{left:50%;bottom:108%;transform:translateX(-50%) scale(.83)}51.1%{left:-32%;bottom:-112%;transform:scale(.5) rotate(57deg)}100%{left:56%;bottom:6%;transform:translateX(-50%) rotate(31deg) scale(.9)}}\n@keyframes vc-trilha{0%{transform:translateY(0)}39%{transform:translateY(7%)}50%{transform:translateY(100%)}50.1%{transform:translateY(-100%)}100%{transform:translateY(0)}}\n@keyframes vc-movel{to{transform:translate(0%,115%) scale(.94)}}\n@keyframes vc-desce{to{transform:translate(-47%,58%) scale(.75)}}\n@keyframes vc-horizonte{to{transform:translateY(50%)}}\n.vc-carga.meter{width:87%;margin:3px auto 0;border-radius:10px;box-shadow:0 0 0 4px #fff3,0 3px 12px #060c3b77;background:#8743d5;line-height:1.3}\n.vc-carga.meter div{padding:9px 0;text-shadow:0 1px 1px #0005}\n.vc-carga.meter div:nth-child(3){font-weight:800;background:linear-gradient(120deg,#ffeb78,#ffbc1c);text-shadow:none}\n.vc-carga #needle{outline:1px solid #232d5c88}\n.vc-carga #needle:before{content:\"\";position:absolute;left:50%;transform:translateX(-50%);bottom:100%;border:10px solid transparent;border-top-color:#fff;border-bottom:0}\n@media(max-width:690px){\n .vc-track{--vc-placa:39px;--vc-altura:clamp(50px,15vw,73px)}\n .vc-track.vc-varios{--vc-altura:clamp(44px,14vw,60px)}\n .vc-track.vc-muitos{--vc-altura:clamp(38px,12vw,45px)}\n .vc-nome{padding:0 3px}.vc-nome strong{display:none}.vc-nome b{height:25px;flex-basis:25px;border-radius:8px;font-size:14px}\n .vc-faixa{grid-template-columns:var(--vc-placa) 1fr 32px}\n .vc-faixa::before{width:12px;right:36px;background-size:12px 12px}.vc-faixa::after{right:54px}\n .vc-pontos{font-size:16px}\n .vc-op{gap:5px;font-size:15px;min-height:50px;padding:7px 4px;flex-wrap:wrap}\n .vc-op svg{width:23px}\n .vc-pistas{gap:7px}\n .vc-missao+.row .btn{font-size:14px;padding:10px 13px}\n .vc-barreira:before{border-width:6px}\n .vc-barreira b{border-width:2px}\n}\n@media(max-width:530px){\n .vc-op{flex-direction:column;font-size:14px;gap:3px}\n .vc-panorama{height:clamp(172px,41vw,213px)}\n .vc-carrinho{width:73%;height:auto;aspect-ratio:336/192;bottom:9%}\n .vc-carrinho .vc-kart{width:100%}\n .vc-jet{right:88%;width:42%}\n .vc-fim .vc-carrinho:has(+.vc-barreira){left:39%}\n .vc-barreira{height:34%}\n .vc-missao+.row .btn{padding:11px 6px;flex:1 1 43%;gap:4px}\n .vc-missao+.row .btn svg{display:none}\n .vc-decolar .vc-planeta{animation-name:vc-movel}\n .vc-planeta{top:2%;height:46%;right:0;width:34%}\n .vc-satelite{left:6%;top:35%}\n .vc-satelite:before{box-shadow:0 2px #64c6f7}\n .vc-fumaca i{width:23px;height:22px}\n}\n@media(max-height:710px) and (min-width:691px){\n .vc-panorama,.vc-cosmos{height:clamp(180px,33vh,230px)}\n .vc-pistas{margin:12px auto}.vc-op{min-height:44px}\n .vc-missao{padding-bottom:18px;margin:6px auto 11px}\n}\n@media(prefers-reduced-motion:reduce){\n .vc-track *,.vc-panorama *,.vc-missao *{animation:none!important;transition:none!important}\n}\n\n/* Roleta do Saber */\n.panel.challenge:has(.par-jogo){padding:clamp(12px,1.6vw,21px)}\n.challenge:has(.par-jogo)>.stagehead{margin-bottom:12px}\n.challenge:has(.par-jogo)>.stagehead p{margin-top:5px;max-width:760px;text-wrap:balance}\n.par-jogo{isolation:isolate;position:relative;margin-inline:auto;overflow:hidden;border-radius:18px;touch-action:manipulation;box-shadow:inset 0 0 0 2px #372a6817}\n.par-jogo button{color:inherit;box-shadow:none;border:none;background:none;margin:0;padding:0;touch-action:manipulation;display:block}\n.par-jogo button:active:not(:disabled){transform:none}\n.par-jogo button:focus-visible{outline:4px solid #fff470;outline-offset:-5px}\n.par-jogo button:disabled{opacity:1}\n.par-jogo svg{pointer-events:none;display:block}\n.par-jogo button,.par-jogo button *{-webkit-tap-highlight-color:transparent;user-select:none;-webkit-user-select:none}\n.par-roleta{display:grid;place-items:center;position:relative;background:radial-gradient(ellipse at 50% 53%,#c24dff 0%,#7b28ce 34%,#3a1793 62%,#151055 95%)}\n.par-brilho,.par-roleta:before,.par-roleta:after{content:\"\";position:absolute;inset:0;pointer-events:none}\n.par-brilho{height:100%;width:100%}\n.par-roleta:before{inset:-100% -20%;background:repeating-conic-gradient(from 12deg,#ae8cff25 0deg,transparent 8deg,transparent 14deg);mask-image:radial-gradient(ellipse,#222 10%,transparent 65%)}\n.par-roleta:after{mix-blend-mode:screen;background:radial-gradient(ellipse 27% 65% at 1% 0%,#26b3ff50,transparent),radial-gradient(ellipse 48% 90% at 100% 100%,#f530b160,transparent)}\n.par-girar{width:min(100%,clamp(310px,55vh,560px));position:relative;z-index:1;aspect-ratio:480/490;border-radius:50%;margin:3px auto 5px!important}\n.par-girar>svg{width:100%;height:auto;overflow:visible;filter:drop-shadow(0 5px 9px #1a003fb3)}\n.par-hub,.par-disco,.par-pino,.par-estrela{transform-box:fill-box;transform-origin:center}\n.par-pino{transform-origin:50% 28%}\n.par-estrela{transform-box:fill-box}\n.par-disco{transform:rotate(var(--par-final))}\n.par-girar:is(:hover,:focus-visible):not(:disabled) .par-hub{transform:scale(1.07)}\n.par-girar:active:not(:disabled) .par-hub{transform:scale(.94)}\n.par-fim .par-botao-texto{display:none}\n.challenge:has(.par-jogo)>.row.center{margin-top:14px}\n@keyframes parSpin{0%{transform:rotate(0deg)}100%{transform:rotate(var(--par-final))}}\n@keyframes parClick{0%,100%{transform:rotate(0deg)}50%{transform:rotate(-10deg)}}\n@keyframes parLamp{0%,24%{opacity:1}50%,82%{opacity:.42}100%{opacity:1}}\n@keyframes parShine{0%,100%{opacity:.55;transform:scale(.76)}50%{opacity:1;transform:scale(1.12)}}\n@keyframes parDim{from{visibility:hidden;opacity:0}to{visibility:visible;opacity:1}}\n@keyframes parHide{0%{visibility:visible;opacity:1}100%{visibility:hidden;opacity:0}}\n@media(prefers-reduced-motion:no-preference){\n .par-estrela{animation:parShine 2s ease-in-out infinite}\n .par-luz{animation:parLamp 1.45s ease-in-out infinite}\n .par-animar .par-disco{animation:parSpin var(--par-tempo) cubic-bezier(.33333333,1,.66666667,1) both}\n .par-animar .par-pino{animation:parClick .13s ease-in-out 13,parClick .28s 1.69s ease-in-out 3}\n .par-hub{transition:transform .2s}\n .par-animar .par-placar-centro{animation:parDim .14s 2.78s both}\n .par-animar .par-botao-texto{display:block;animation:parHide .12s 2.66s both}\n .challenge:has(.par-animar.par-roleta)>.stagehead{position:relative}\n .challenge:has(.par-animar.par-roleta)>.stagehead:before{content:\"Girando…\";font-size:24px;position:absolute;inset:0;display:grid;place-items:center;font-weight:800;color:var(--theme);animation:parHide .1s 2.68s both}\n .challenge:has(.par-animar.par-roleta)>.stagehead>*,.par-animar.par-roleta+.row{animation:parDim .15s 2.78s both}\n .challenge:has(.par-animar.par-tiro)>.stagehead>*,.par-animar.par-tiro+.row{animation:parDim .14s .3s both}\n}\n/* Tiro ao Alvo */\n.par-tiro{background:#7ad7fc}\n.par-campo{position:relative;height:clamp(223px,44vh,410px);width:100%;cursor:crosshair;overflow:hidden;border-radius:inherit;container-type:size;--par-d:min(44%,clamp(155px,34vh,316px))}\n.par-campo:disabled{cursor:default}\n.par-campo:focus-visible:after{content:\"\";position:absolute;inset:4px;pointer-events:none;border-radius:16px;border:4px solid #fff878;box-shadow:inset 0 0 0 2px #181b50}\n.par-fundo,.par-bandeiras{position:absolute;inset:0;width:100%;height:100%}\n.par-bandeiras{height:17%}\n.par-rail{position:absolute;left:0;right:0;top:89%;height:5.4%;background:linear-gradient(#222042 0 9%,#d6edff 10% 22%,#789ec7 23% 52%,#325d8d 53% 71%,#24375c 72%);box-shadow:0 6px 6px #26372b62}\n.par-rail:before{content:\"\";position:absolute;inset:25% 0 42%;background:radial-gradient(circle at 12px 50%,#303455 0 2px,transparent 2.5px) repeat-x;background-size:58px 100%}\n.par-alvo,.par-local{position:absolute;top:50%;left:clamp(calc(var(--par-d)/2 + 3%),var(--par-cx),calc(97% - var(--par-d)/2));width:var(--par-d);aspect-ratio:1;transform:translate(-50%,-50%);pointer-events:none}\n.par-circulos{position:relative;width:100%;height:auto;filter:drop-shadow(0 4px 0 #552a20) drop-shadow(1px 7px 5px #172b4d55)}\n.par-poste{position:absolute;top:50%;height:42cqh;min-height:50%;left:44%;width:12%;border:2px solid #502d1a;background:linear-gradient(90deg,#ef9b4c 0 30%,#b36139 30% 55%,#854022 56% 61%,#b36139 62%);border-radius:4px}\n.par-poste:before{content:\"\";height:10px;width:187%;background:linear-gradient(#fed794,#f09641 50%,#914025 51%);position:absolute;bottom:-4px;left:-43%;border-radius:4px;border:2px solid #4a2a19}\n.par-reticulo{position:absolute;width:clamp(48px,7vw,82px);top:50%;left:50%;transform:translate(-50%,-50%);filter:drop-shadow(0 1px 2px #14204880)}\n@media(hover:hover){.par-campo:hover:not(:focus-visible) .par-reticulo{opacity:.4}}\n.par-impacto{position:absolute;width:clamp(50px,8.7vw,111px);height:auto;aspect-ratio:1;transform-origin:0 0;z-index:3}\n.par-impacto>svg{position:absolute;left:-12.5%;top:-12.5%;width:100%;height:100%;transform-origin:12.5% 12.5%;transform:scaleX(var(--par-r));filter:drop-shadow(2px 3px 1px #130d4155)}\n.par-onda{position:absolute;left:-50%;top:-50%;width:100%;height:100%;border-radius:50%;opacity:0;border:5px solid #fff8c4}\n.par-raio{position:absolute;left:-3%;top:-10%;width:6%;height:20%;opacity:0;background:var(--par-c);border-radius:100%}\n@keyframes parMove{0%,100%{left:calc(var(--par-d)/2 + 3%)}50%{left:calc(97% - var(--par-d)/2)}}\n@keyframes parDart{\n 0%{transform:translate(var(--par-x),var(--par-y)) scale(1.9) rotate(16deg)}\n 84%{transform:translate(0,0) scale(.84) rotate(-8deg)}\n 100%{transform:none}\n}\n@keyframes parHit{0%,100%{transform:translate(-50%,-50%)}40%{transform:translate(-50%,-50%) rotate(5deg) scale(.94)}70%{transform:translate(-50%,-50%) rotate(-2deg) scale(1.01)}}\n@keyframes parOndas{0%{opacity:.92;transform:scale(.22)}100%{opacity:0;transform:scale(1.5)}}\n@keyframes parRaios{0%{opacity:1;transform:rotate(var(--par-grau)) translateY(-90%)}100%{opacity:0;transform:rotate(var(--par-grau)) translateY(-410%) scale(.7)}}\n@media(prefers-reduced-motion:no-preference){\n .par-tiro:not(.par-fim) .par-alvo{animation:parMove 5.4s ease-in-out infinite}\n .par-animar .par-impacto{animation:parDart .36s cubic-bezier(.27,.52,.56,1) both}\n .par-animar .par-onda{animation:parOndas .5s .3s both}\n .par-animar .par-raio{animation:parRaios .45s .3s both}\n .par-animar .par-acerto .par-alvo{animation:parHit .32s .3s both}\n}\n@media(max-width:680px){\n .par-jogo{border-radius:12px}\n .par-campo{height:clamp(210px,68vw,330px);--par-d:min(48%,255px)}\n .par-bandeiras{width:150%;left:-25%;height:15%}\n .par-reticulo{width:46px}\n .par-girar{max-width:370px}\n .challenge:has(.par-jogo)>.stagehead p{font-size:14px}\n}\n@media(max-height:660px) and (min-width:681px){\n .par-girar{width:min(100%,clamp(240px,49vh,315px))}\n .par-campo{height:clamp(200px,40vh,265px);--par-d:min(45%,clamp(142px,30vh,198px))}\n}\n\n/* Mapas cooperativos do grupo. As pistas permanecem disponíveis na vez de cada equipe. */\n.panel.challenge:has(.dp-palco){padding:clamp(12px,1.5vw,23px)}\n.challenge:has(.dp-palco) .stagehead p{max-width:800px}\n.dp-palco{display:grid;grid-template-columns:1fr minmax(0,44%);align-items:center;gap:clamp(10px,1.7vw,20px);isolation:isolate;overflow:hidden;line-height:1.2;max-width:985px;margin:auto;border-radius:21px;padding:clamp(11px,1.35vw,17px);color:white;font-weight:700;position:relative}\n.dp-mar{background:radial-gradient(ellipse at 5% 0%,#0e699b,transparent 62%),linear-gradient(140deg,#092952,#043c62);--dp-orla:#58cfed69;--dp-quadro:#002e57;--dp-acao:#093657;--dp-marca:#61eadc}\n.dp-terra{background:radial-gradient(ellipse at 5% 0%,#1b8c69,transparent 62%),linear-gradient(140deg,#164736,#043937);--dp-orla:#7bb85666;--dp-quadro:#3b3323;--dp-acao:#09493c;--dp-marca:#b9f48e}\n.dp-cartaz{min-width:0;overflow:hidden;display:grid;border-radius:16px;background:var(--dp-acao);box-shadow:0 0 0 1px var(--dp-orla),0 4px 14px #00193749}\n.dp-topo,.dp-pontos,.dp-pontos>span,.dp-casa,.dp-pista,.dp-canto{display:flex;align-items:center;justify-content:center}\n.dp-topo,.dp-pontos{gap:7px;padding:11px 14px;font-size:clamp(14px,1.55vw,17px)}\n.dp-topo span{margin-left:auto;color:#ecffff;text-align:right}\n.dp-topo svg{width:27px}\n.dp-topo b{color:var(--dp-marca);white-space:nowrap}\n.dp-pontos{background:#071e2f33;justify-content:space-evenly;gap:4px;padding:12px 6px 14px}\n.dp-pontos span{gap:6px}\n.dp-pontos b{color:#ffdf61;font-weight:800;font-size:1.23em}\n.dp-vista{width:100%;display:block}\n.dp-mapa{display:grid;gap:clamp(5px,.72vw,9px);border-radius:18px;background:var(--dp-quadro);padding:clamp(7px,1vw,12px);box-shadow:inset 0 2px 8px #021a2c6b,0 0 0 1px var(--dp-orla);grid-template-columns:repeat(5,minmax(0,1fr));width:100%;max-width:418px;justify-self:center;align-content:center;position:relative}\n.dp-mar .dp-mapa{grid-template-columns:.43fr repeat(5,minmax(0,1fr))}\n.dp-canto{padding:0;aspect-ratio:1}\n.dp-canto svg{width:100%}\n.dp-pista{font-size:clamp(17px,2vw,23px);color:#7dffda;font-weight:800}\n.dp-vazia{color:#87b9d1}\n.dp-palco .dp-casa{position:relative;isolation:isolate;min-width:0;aspect-ratio:1.05;border-radius:19%;background:#073d69;line-height:1.03;padding:0;font-size:clamp(16px,2vw,23px);font-weight:800;color:#fff;text-shadow:0 2px 2px #0d295980;opacity:1;transition:transform .15s,filter .12s}\n.dp-casa svg{width:75%;height:75%;position:absolute}\n.dp-mar .dp-livre{background:radial-gradient(ellipse at 12% 0%,#20c1eb 0%,transparent 50%),linear-gradient(#108fe0,#0754b1);box-shadow:inset 0 3px 0 #54d5ff,inset 0 -4px 0 #093589,0 3px 0 #041f44}\n.dp-mar .dp-livre:before{content:\"\";position:absolute;inset:10% 12% auto 12%;height:14%;opacity:.65;background:radial-gradient(123% 160% at 20% -95%,transparent 49%,#cafdff 51% 61%,transparent 64%) no-repeat left center/50% 100%,radial-gradient(120% 170% at 60% 146%,transparent 53%,#85e8f8 56% 66%,transparent 70%) no-repeat right center/58% 100%}\n.dp-terra .dp-livre{background:radial-gradient(ellipse at 16% 6%,#b7ed43 0%,transparent 32%),linear-gradient(#69b639,#198047 78%,#754226 78%);box-shadow:inset 0 3px 0 #b5e442,inset 0 -5px 0 #824224,inset 0 -9px 0 #b56c34,0 3px 0 #241a10;text-shadow:0 1px 3px #002715,0 1px 1px #002715;padding-bottom:6%}\n.dp-terra .dp-livre:before{content:\"\";position:absolute;inset:0 9% auto auto;height:21%;width:23%;background:#abe344;clip-path:polygon(34% 100%,0% 24%,45% 46%,40% 0%,70% 47%,100% 22%,77% 100%)}\n.dp-palco .dp-atingido{background:linear-gradient(160deg,#f97639,#aa123e);box-shadow:inset 0 2px 0 #ffb386}\n.dp-palco .dp-afundou{background:linear-gradient(135deg,#a648ca,#722680);box-shadow:inset 0 2px 0 #e49dff}\n.dp-palco .dp-perigo{background:#bc392e;box-shadow:inset 0 2px 5px #5b1126}\n.dp-palco .dp-segura{background:linear-gradient(145deg,#edd191,#fff3b8);text-shadow:none;color:#0c4a74;font-size:clamp(22px,2.4vw,29px);box-shadow:inset 0 3px 4px #6b300b66}\n.dp-palco .dp-n0{color:#11634e}\n.dp-palco .dp-n2{color:#7e3f02}\n.dp-palco :is(.dp-n3,.dp-n4,.dp-n5){color:#a32b2b}\n.dp-palco .dp-casa:not(:disabled):is(:hover,:focus-visible){filter:brightness(1.12);transform:translateY(-3px);outline:3px solid #fff894;outline-offset:1px;z-index:2}\n.dp-palco .dp-pick{outline:3px solid #ffe040;outline-offset:1px;z-index:5}\n.dp-burst{pointer-events:none;position:absolute;inset:0;display:none}\n.dp-fogo{opacity:0}\n@media(prefers-reduced-motion:no-preference){\n .dp-embalando{transform-origin:50% 74%;animation:dp-flutua 3.5s ease-in-out infinite alternate}\n .dp-ondas{animation:dp-marola 2.9s ease-in-out infinite alternate}\n .dp-nuvens{animation:dp-nuvem 16s ease-in-out infinite alternate}\n .dp-radar{transform-origin:16px 16px;animation:dp-scan 4s infinite linear}\n .dp-pisca{animation:dp-luz 1.6s infinite ease-in-out alternate}\n .dp-atua .dp-navio{animation:dp-recuo .82s both;transform-origin:47% 80%}\n .dp-atua .dp-canhao{animation:dp-recuo .54s both}\n .dp-atua .dp-fogo{animation:dp-boca .36s both;transform-origin:390px 114px}\n .dp-atua .dp-vagao{animation:dp-salto .57s ease-out;transform-origin:50% 83%}\n .dp-atua .dp-burst{display:block;--dp-atraso:.226s}\n .dp-terra .dp-burst{--dp-atraso:.14s}\n .dp-burst u,.dp-burst b,.dp-burst i{position:absolute;top:50%;left:50%;border-radius:50%;background:transparent;opacity:0}\n .dp-burst u,.dp-burst b{width:170%;aspect-ratio:1;border:4px solid #fff093;animation:dp-choque .66s var(--dp-atraso) ease-out}\n .dp-burst b{width:195%;border:none;background:radial-gradient(circle,#fff291 0%,#ffbb19 25%,#ff602c 50%,#e5311d00 72%);animation:dp-nucleo .61s var(--dp-atraso) ease-out}\n .dp-splash u{border-color:#bcf2ff}\n .dp-splash b{background:radial-gradient(circle,#e7faff 0%,#58dbff 40%,#0ab1f100 72%)}\n .dp-chime b{background:radial-gradient(circle,#fff 0%,#9fffb7 37%,#40f1a500 72%)}\n .dp-burst i{width:8%;height:24%;box-shadow:0 0 6px #ffffffa6;animation:dp-faíscas .64s var(--dp-atraso) ease-out}\n .dp-atua:has(.dp-explosion) .dp-mapa{animation:dp-treme .38s .26s both}\n @keyframes dp-treme{20%{transform:translate(3px,-2px)}45%{transform:translate(-3px,2px)}63%{transform:translate(2px,3px)}80%{transform:translate(-1px,-1px)}}\n @keyframes dp-flutua{from{transform:translateY(-4px) rotate(-1.8deg)}to{transform:translateY(4px) rotate(1.4deg)}}\n @keyframes dp-marola{to{transform:translate(-7px,4px)}}\n @keyframes dp-nuvem{to{transform:translateX(39px)}}\n @keyframes dp-scan{to{transform:rotate(360deg)}}\n @keyframes dp-luz{from{opacity:.16}to{opacity:1}}\n @keyframes dp-boca{0%,89%{opacity:0;transform:scale(.1)}30%,50%{opacity:1;transform:scale(1.84)}}\n @keyframes dp-recuo{0%,100%{transform:none}17%{transform:translate(-13px,3px) rotate(-1deg)}47%{transform:translate(4px,-1px)}}\n @keyframes dp-salto{0%,100%{transform:none}32%{transform:translateY(-12px) rotate(2deg)}68%{transform:translateY(-3px) rotate(-1deg)}}\n @keyframes dp-choque{0%{opacity:.94;transform:translate(-50%,-50%) scale(.1)}100%{opacity:0;transform:translate(-50%,-50%) scale(1.6)}}\n @keyframes dp-nucleo{0%{opacity:.9;transform:translate(-50%,-50%) scale(.15)}35%{opacity:1;transform:translate(-50%,-50%) scale(.98)}100%{opacity:0;transform:translate(-50%,-50%) scale(1.25)}}\n @keyframes dp-faíscas{0%{transform:translate(-50%,-50%) rotate(var(--dp-angle)) translateY(0);opacity:1}60%{opacity:.95}100%{transform:translate(-50%,-50%) rotate(var(--dp-angle)) translateY(var(--dp-dist)) scale(.5);opacity:0}}\n}\n@media(max-width:810px){\n .dp-palco{grid-template-columns:1fr 46%;padding:11px;gap:11px}\n .dp-topo,.dp-pontos{font-size:14px;padding:9px 7px}\n .dp-pontos>span{gap:4px}\n .dp-topo svg{width:20px}\n .dp-mapa{gap:6px;padding:8px}\n}\n@media(max-width:690px){\n .dp-palco{grid-template-columns:1fr;gap:12px;max-width:440px;padding:10px;margin:auto}\n .dp-cartaz{grid-template-columns:46% 1fr;align-items:stretch;border-radius:12px}\n .dp-vista{grid-column:1;grid-row:1/3;align-self:center}\n .dp-topo{font-size:12.5px;justify-content:center;gap:0;flex-direction:column;padding:6px 0 3px}\n .dp-topo span{margin:2px 0 0;text-align:center}\n .dp-topo svg{display:none}\n .dp-pontos{padding:4px;gap:1px;font-size:11.7px}\n .dp-pontos span{gap:2px;flex-direction:column}\n .dp-pontos b{font-size:14px}\n .dp-mapa{max-width:350px}\n .dp-pista{font-size:16px}\n .dp-palco .dp-casa{font-size:17px}\n .dp-palco .dp-segura{font-size:20px}\n .dp-vazia{color:#9cdeff}\n .panel.challenge:has(.dp-palco){padding:10px}\n .challenge:has(.dp-palco) .stagehead p{font-size:14px;line-height:1.3}\n}\n@media(max-width:390px){\n .dp-palco{padding:7px;gap:7px;border-radius:15px}\n .dp-cartaz{grid-template-columns:41% 1fr}\n .dp-pontos{font-size:10.6px}\n .dp-topo{font-size:11.8px}\n .dp-mapa{gap:4px;padding:6px}\n .dp-palco .dp-casa{font-size:15.5px}\n}\n@media(max-width:350px){\n .dp-cartaz{grid-template-columns:39% 1fr}\n .dp-topo,.dp-pontos{font-size:10.4px}\n .dp-palco{padding:5px}\n .dp-pista{font-size:14px}\n .dp-mar .dp-mapa{grid-template-columns:.38fr repeat(5,minmax(0,1fr))}\n}\n\n.pen-palco{display:block;position:relative;width:100%;min-height:220px;max-height:440px;aspect-ratio:1000/440;overflow:hidden;isolation:isolate;border-radius:20px;background:#139aec;container-type:inline-size}\n.pen-campo{position:absolute;height:100%;aspect-ratio:1000/440;top:0;left:50%;transform:translateX(-50%)}\n.pen-campo .pen-cena{display:block;width:100%;height:100%;max-width:none;max-height:none;fill:initial;stroke:none}\n.pen-palco button.pen-alvo{position:absolute;top:28%;transform:translate(-50%,-50%);box-sizing:border-box;display:flex;align-items:center;justify-content:center;gap:7px;width:16.5%;max-width:153px;height:12%;min-height:40px;min-width:0;max-height:50px;padding:0 2px;color:white;letter-spacing:0;line-height:1.05;font-family:inherit;font-size:clamp(13px,2cqw,18px);font-weight:800;border-radius:100px;border:2px solid white;background:linear-gradient(175deg,#259fff 1%,#0962eb 52%,#1146cc 98%);box-shadow:0 4px 0 #06287e,0 6px 13px #01235988,inset 0 2px 0 #ffffff4d;text-shadow:0 1px 2px #00339b;cursor:pointer;touch-action:manipulation;transition:background .16s,transform .16s}\n.pen-palco button.pen-alvo:is(:hover,:focus-visible){background:linear-gradient(#fffa92,#ffcc20);color:#133372;text-shadow:none;box-shadow:0 4px 0 #ce681a,0 8px 18px #07469c55;transform:translate(-50%,-54%)}\n.pen-palco button.pen-alvo:active{transform:translate(-50%,-44%);box-shadow:0 2px 0 #07287e}\n.pen-palco button.pen-alvo:focus-visible{outline:3px solid #05143f;outline-offset:4px}\n.pen-mira{display:none;flex:0 0 auto;width:16px;height:16px;box-sizing:border-box;border:2px solid currentColor;border-radius:50%;position:relative}\n.pen-mira:after{content:\"\";position:absolute;inset:3px;border-radius:50%;background:currentColor}\n@container (max-width:670px){.pen-palco button.pen-alvo{top:25.2%;min-height:38px}}\n@container (min-width:720px){.pen-mira{display:block}}\n.pen-goleiro,.pen-braco,.pen-chute,.pen-flash,.pen-respira,.pen-sombra-g,.pen-sombra-b{transform-origin:0 0;transform-box:view-box}\n.pen-pronto .pen-respira{animation:pen-respira 1.15s ease-in-out infinite alternate}\n.pen-pronto .pen-braco{animation:pen-prepara .85s ease-in-out infinite alternate}\n.pen-palco:is(.pen-gol,.pen-defesa) .pen-goleiro{transform:translate(var(--pen-gx),var(--pen-gy)) rotate(var(--pen-ang))}\n.pen-palco:is(.pen-gol,.pen-defesa) .pen-braco{transform:rotate(calc(var(--pen-a) + var(--pen-repouso))) scaleX(1)}\n.pen-palco:is(.pen-gol,.pen-defesa) .pen-sombra-g{transform:translateX(var(--pen-gx)) scaleX(1.2);opacity:.65}\n.pen-palco:is(.pen-gol,.pen-defesa) .pen-sombra-b{opacity:0}\n.pen-flash{opacity:0}\n.pen-gol .pen-chute{transform:translate(var(--pen-queda),-126px) scale(.54) rotate(var(--pen-rot))}\n.pen-defesa .pen-chute{transform:translate(var(--pen-rebate),-58px) scale(.86) rotate(var(--pen-rot))}\n.pen-anima .pen-sombra-b{animation:pen-some .36s ease-out both}\n.pen-anima .pen-sombra-g{animation:pen-pulo .5s .12s ease-out both}\n.pen-anima .pen-goleiro{animation:pen-salto .65s .08s ease-out both}\n.pen-anima .pen-braco{animation:pen-luva .83s .14s ease-out both}\n.pen-anima .pen-flash{animation:pen-estalo .45s .56s ease-out both}\n.pen-anima.pen-gol .pen-chute{animation:pen-gol 1s linear both}\n.pen-anima.pen-defesa .pen-chute{animation:pen-rebate 1s linear both}\n@keyframes pen-prepara{from{transform:rotate(3deg)}to{transform:rotate(-7deg)}}\n@keyframes pen-respira{from{transform:translate(-3px,0)}to{transform:translate(3px,3px) scale(1,.96)}}\n@keyframes pen-some{from{opacity:1}to{opacity:0}}\n@keyframes pen-salto{0%{transform:translate(0,0) rotate(0)}13%{transform:translate(0,4px)}85%{transform:translate(var(--pen-gx),calc(var(--pen-gy) - 8px)) rotate(var(--pen-ang))}100%{transform:translate(var(--pen-gx),var(--pen-gy)) rotate(var(--pen-ang))}}\n@keyframes pen-pulo{0%{transform:none;opacity:1}100%{transform:translateX(var(--pen-gx)) scaleX(1.2);opacity:.65}}\n@keyframes pen-luva{0%{transform:rotate(0) scaleX(1)}55%,65%{transform:rotate(var(--pen-a)) scaleX(var(--pen-alcance))}100%{transform:rotate(calc(var(--pen-a) + var(--pen-repouso))) scaleX(1)}}\n@keyframes pen-gol{\n 0%{transform:translate(0,0) scale(1) rotate(0)}\n 24%{transform:translate(calc(var(--pen-x)*.48),-126px) scale(.75) rotate(calc(var(--pen-rot)*.38))}\n 58%{transform:translate(var(--pen-x),var(--pen-y)) scale(.5) rotate(calc(var(--pen-rot)*.76))}\n 62%{transform:translate(var(--pen-x),calc(var(--pen-y) + 4px)) scale(.45) rotate(calc(var(--pen-rot)*.79));animation-timing-function:ease-in}\n 90%{transform:translate(var(--pen-queda),-124px) scale(.54) rotate(calc(var(--pen-rot)*.93))}\n 96%{transform:translate(var(--pen-queda),-133px) scale(.54) rotate(calc(var(--pen-rot)*.97))}\n 100%{transform:translate(var(--pen-queda),-126px) scale(.54) rotate(var(--pen-rot))}}\n@keyframes pen-rebate{\n 0%{transform:translate(0,0) scale(1) rotate(0)}\n 24%{transform:translate(calc(var(--pen-x)*.48),-126px) scale(.75) rotate(calc(var(--pen-rot)*.38))}\n 58%{transform:translate(var(--pen-x),var(--pen-y)) scale(.54) rotate(calc(var(--pen-rot)*.76))}\n 63%{transform:translate(var(--pen-x),var(--pen-y)) scale(.63,.48) rotate(calc(var(--pen-rot)*.8));animation-timing-function:ease-in}\n 100%{transform:translate(var(--pen-rebate),-58px) scale(.86) rotate(var(--pen-rot))}}\n@keyframes pen-estalo{from{opacity:0;transform:scale(.3)}21%{opacity:1;transform:scale(.74)}to{opacity:0;transform:scale(1.65)}}\n@media(prefers-reduced-motion:reduce){.pen-palco *{animation:none!important;transition:none!important}}\n";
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

})();