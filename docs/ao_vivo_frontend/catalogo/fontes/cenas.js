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
  const pts=stats(m,i).pts,anda=last?.team===i&&last.pts>0;
  const x=val=>Math.min(100,val/meta*100)+'%';
  return `<div class="vc-faixa ${anda?'vc-avanca':''}" style="--vc-cor:${colors[i]};--vc-chega:${x(pts)};--vc-parte:${x(pts-(anda?last.pts:0))}" aria-label="${e(nome)}, ${pts} de ${meta} casas">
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
