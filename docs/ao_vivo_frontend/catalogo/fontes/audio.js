// Sons locais do jogo. Um barramento de volume e um limitador por aba.
const samples=@@sons@@;
const decoded=Object.create(null), efeitosAtivos=new Set();
let master, textura, ultimoTick=0, volume=Math.max(0,Math.min(100,Number(read('volume',76))));
function somPronto(){
 if(!sound||!volume)return false;
 try{
  if(!ctx){
   const AC=window.AudioContext||window.webkitAudioContext;
   if(!AC)return false;
   ctx=new AC();master=ctx.createGain();master.gain.value=volume/100;
   const comp=ctx.createDynamicsCompressor();comp.threshold.value=-12;comp.ratio.value=5;comp.attack.value=.003;comp.release.value=.14;
   master.connect(comp);comp.connect(ctx.destination);
   textura=ctx.createBuffer(1,ctx.sampleRate,ctx.sampleRate);
   const pcm=textura.getChannelData(0);for(let i=0;i<pcm.length;i++)pcm[i]=Math.random()*2-1;
   for(const [k,s] of Object.entries(samples)){
    const bytes=Uint8Array.from(atob(s),c=>c.charCodeAt(0));
    ctx.decodeAudioData(bytes.buffer,b=>{decoded[k]=b},()=>{})
   }
  }
  if(ctx.state==='suspended'||ctx.state==='interrupted')ctx.resume().catch(()=>{});
  return !!master
 }catch{return false}
}
function calar(){
 for(const n of efeitosAtivos){try{n.stop()}catch{}}
 efeitosAtivos.clear()
}
function ajustarVolume(valor){
 volume=Math.min(100,Math.max(0,+valor));write('volume',volume);
 sound=volume>0;write('som',sound);
 if(!sound)calar();else somPronto();
 if(master)master.gain.setTargetAtTime(volume/100,ctx.currentTime,.02);
 const sw=document.querySelector('button[data-action=sound]');
 if(sw)sw.outerHTML=ib('sound',sound?'Desativar som':'Ativar som',sound?'audio':'silent')
}
function toggleSom(){
 if(!sound&&!volume){ajustarVolume(70);sfx('chime');return}
 sound=!sound;write('som',sound);
 if(!sound)calar();else sfx('chime');
 const sw=document.querySelector('button[data-action=sound]');
 if(sw)sw.outerHTML=ib('sound',sound?'Desativar som':'Ativar som',sound?'audio':'silent');
 const v=$('somNivel');if(v){v.value=sound?volume:0;v.nextElementSibling.textContent=v.value+'%'}
}
function mixer(){
 const v=sound?volume:0;
 return '<label class="mix-som" title="Volume dos efeitos">'+ic('audio',18)+'<input id="somNivel" aria-label="Volume dos efeitos" min="0" max="100" step="1" type="range" value="'+v+'"><output for="somNivel">'+v+'%</output></label>'
}
function sfx(tipo,ganho=1,rate=1,delay=0){
 if(!somPronto())return;
 try{
  const t=ctx.currentTime+Math.max(0,delay), taxa=Math.max(.35,Math.min(3,rate));
  const start=(n,tempo,dur)=>{n.onended=()=>efeitosAtivos.delete(n);efeitosAtivos.add(n);n.start(tempo);n.stop(tempo+dur)};
  const amp=(vol,at,dur,attack=.004)=>{
   const g=ctx.createGain();g.connect(master);
   g.gain.setValueAtTime(.0001,at);g.gain.linearRampToValueAtTime(Math.max(.0001,vol*ganho),at+attack);
   g.gain.exponentialRampToValueAtTime(.0001,at+dur);return g
  };
  const tone=(a,b,dur,v,shift=0,forma='sine')=>{
   const at=t+shift,n=ctx.createOscillator();n.type=forma;
   n.frequency.setValueAtTime(a*taxa,at);n.frequency.exponentialRampToValueAtTime(b*taxa,at+dur*.84);
   n.connect(amp(v,at,dur));start(n,at,dur+.02)
  };
  const noise=(f,ate,dur,v,offset=0,q=1)=>{
   const at=t+offset,n=ctx.createBufferSource(),flt=ctx.createBiquadFilter();
   n.buffer=textura;n.loop=true;flt.type='bandpass';flt.Q.value=q;
   flt.frequency.setValueAtTime(f*taxa,at);flt.frequency.exponentialRampToValueAtTime(ate*taxa,at+dur);
   n.connect(flt);flt.connect(amp(v,at,dur,.009));start(n,at,dur)
  };
  if(decoded[tipo]){
   const b=ctx.createBufferSource(),g=ctx.createGain();b.buffer=decoded[tipo];b.playbackRate.value=taxa;
   g.gain.value=ganho*(tipo==='cheer'?.71:1);b.connect(g);g.connect(master);start(b,t,b.buffer.duration/taxa+.05)
  }
  switch(tipo){
   case 'engine':tone(70,255,.94,.115,.035,'triangle');noise(480,1860,.98,.13,.14);break;
   case 'shot':noise(3900,710,.14,.38);tone(300,80,.12,.13);break;
   case 'explosion':tone(158,38,.65,.5);noise(900,71,.93,.82);noise(4600,230,.46,.39,.03);break;
   case 'splash':noise(1200,3200,.43,.19);break;
   case 'rocket':noise(170,4100,1.76,.65,.04);tone(94,970,1.36,.21,.15,'triangle');break;
   case 'chime':case 'good':tone(860,1170,.31,.17);tone(1720,2340,.32,.055);tone(1540,1560,.42,.09,.08);break;
   case 'wrong':tone(274,128,.29,.14,0,'triangle');break;
   case 'kick':noise(2300,280,.19,.53);tone(172,51,.2,.46);noise(780,2400,.28,.20,.09);break;
   case 'impact':tone(272,107,.15,.22);noise(2320,700,.19,.46);break;
   case 'tick':tone(875,502,.084,.13,0,'triangle');noise(3450,2150,.055,.26);break;
   case 'spin':noise(315,3600,.64,.32,0,2);break;
   case 'sonar':tone(1020,980,.58,.135);tone(1020,980,.46,.045,.17);break;
   case 'dig':noise(2280,432,.27,.45);noise(812,142,.31,.31,.08);break;
   case 'start':noise(410,2400,.33,.23);tone(348,701,.29,.115,.03,'triangle');break;
   case 'clock':tone(880,860,.15,.12);break;
   case 'coin':tone(1390,1440,.21,.13);tone(2770,2800,.21,.037);tone(1995,2010,.42,.105,.07);break;
   case 'bell':for(let k=0;k<3;k++){tone(1730,1726,.34,.085,k*.107);tone(3090,3068,.25,.052,k*.107)}break;
   case 'flip':noise(2700,650,.19,.26);tone(572,871,.083,.095);break;
   case 'step':for(let j=0;j<4;j++){noise(783,160,.18,.29,j*.145);tone(135,60,.12,.17,j*.145)}break;
   case 'brake':noise(2600,870,.61,.37,0,5);tone(984,258,.55,.106,0,'triangle');break;
   case 'tap':tone(633,389,.12,.117);noise(3000,480,.079,.09);break;
   case 'select':tone(526,780,.137,.12);break
  }
 }catch{/* A partida continua caso o navegador bloqueie o áudio. */}
}
function fx(up=true){sfx(up?'good':'wrong')}
function clockTick(remaining){
 let s=Math.ceil(remaining/1000);
 if(s>0&&s<=5&&s!==ultimoTick)sfx('clock',s===1?1:.7,s===1?1.28:1);
 ultimoTick=s
}
function cenaSom(g,pontos,t){
 if(g===0){sfx('kick');if(t.pick===t.hidden)sfx('impact',1,.87,.58);else sfx('cheer',.84,1,.58)}
 if(g===1)sfx('bell');
 if(g===2){if(pontos>0)sfx('engine',.99,pontos===2?1.04:.92);else{sfx('brake');sfx('impact',1,.8,.43)}}
 if(g===3)sfx('rocket');
 if(g===4){sfx('coin');if(pontos>=2)sfx('coin',.7,1.2,.17)}
 if(g===5)sfx('flip')
}
document.addEventListener('pointerdown',()=>{if(sound)somPronto()},{passive:true});
document.addEventListener('keydown',()=>{if(sound)somPronto()});
document.addEventListener('input',ev=>{if(ev.target.id==='somNivel'){const el=ev.target;ajustarVolume(el.value);el.nextElementSibling.textContent=el.value+'%'}});
document.addEventListener('change',ev=>{if(ev.target.id==='somNivel')sfx('select')});
document.addEventListener('visibilitychange',()=>{if(document.hidden)calar()});
