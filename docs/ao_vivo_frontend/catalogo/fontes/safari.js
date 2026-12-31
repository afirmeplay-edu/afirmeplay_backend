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
