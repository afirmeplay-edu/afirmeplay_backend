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
