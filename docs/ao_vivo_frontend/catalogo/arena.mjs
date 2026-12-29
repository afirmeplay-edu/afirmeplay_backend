// Gera a versão da área de jogo compartilhada pelos celulares e pela projeção.
// O servidor continua sendo o único responsável pelo estado e pelos pontos.
import {readFileSync,writeFileSync} from 'node:fs'
const ler=f=>readFileSync(new URL('fontes/'+f,import.meta.url),'utf8')
const salvar=(f,s)=>writeFileSync(new URL('../web/'+f,import.meta.url),s)
const ate=(s,b)=>{if(!s.includes(b))throw Error('Confira '+b);return s.slice(0,s.indexOf(b))}
const desde=(s,b)=>{if(!s.includes(b))throw Error('Confira '+b);return s.slice(s.indexOf(b))}
const css=['layout','partida','mobile','modernizar','cenas','par','dupla','penalti'].map(x=>ler(x+'.css')).join('\n').replaceAll(':root',':host')
const base=ate(desde(ler('interface.js'),'const e='),'const logo=')
const imagens=['penalti','cenas','safari'].map(x=>ler(x+'.js')).join('\n')
const roleta=ate(ler('par.js'),'function parAction').replaceAll('PONTOS','ESTRELAS').replaceAll('PONTO','ESTRELA')
const desafio=ate(desde(ler('desafios.js'),'function sack'),'function resolve')
 .replace('O acerto já vale 1 ponto.','A jogada já vale 1 estrela.')
 .replace("btn('continue',nextLabel(),'next','theme')","''")
const mapas=desde(ler('dupla.js'),'function dpArteMar')
 .replace(/const partes=mar[\s\S]+?const pista=/,"const ponta=(d.fim?'Novo mapa a seguir':d.contagem+(mar?' de 3 navios afundados':' de 5 minas reveladas'));const pista=")
 .replace(/const n=partes.filter.*?;/,'const n=(col?d.colunas:d.linhas)[i];')
 .replace(/const barco=d.frota.find.*?;/,"const barco=d.visiveis[i]!=='agua',afundou=d.visiveis[i]==='afundou';")
 .replace(/const perigo=d.minas.includes.*?;/,'const perigo=d.visiveis[i]===-1,n=d.visiveis[i];')
if(/d\.minas|d\.frota|dpTerminou/.test(mapas))throw Error('As pistas dos mapas precisam ser públicas.')
const app=readFileSync(new URL('projecao.js',import.meta.url),'utf8')
salvar('arena.js',["'use strict';window.Arena=(()=>{",base,imagens.replace('anda=last?.team===i&&last.pts>0','anda=m.logs[i].passos>0').replace('anda?last.pts:0','anda?m.logs[i].passos:0'),roleta,"const dpCoord=i=>'ABCDE'[Math.floor(i/5)]+(1+i%5);",mapas,desafio,'const css='+JSON.stringify(css)+';',app,'})();'].join('\n'))
const sons=Object.fromEntries(['engine','rocket','shot','splash','explosion','cheer'].map(k=>[k,readFileSync(new URL('fontes/sons/'+k+'.wav',import.meta.url)).toString('base64')]))
const audio=ate(ler('audio.js'),"document.addEventListener('pointerdown'").replace('@@sons@@',JSON.stringify(sons))
salvar('efeitos.js',"'use strict';window.Efeitos=(()=>{let sound=true,ctx;const read=(k,d)=>d;\n"+audio+`
return {
 iniciar(ativo,nivel){sound=ativo;volume=nivel*100;if(!ativo)calar();else somPronto();if(master)master.gain.value=nivel},
 parar:calar,
 tocar(g,t){
 if(!sound||document.hidden)return
 calar();cenaSom(g,t.estrelas,t)
 if(g===6)sfx('step')
 if(g===7){
  sfx('spin',.57)
  for(let a=15;a<t.graus;a+=30){
   const time=1-Math.cbrt(1-a/t.graus)
   sfx('tick',.25+time*.4,1.26-.44*time,time*2.8)
  }
  sfx('chime',.7,1.15,2.8)
 }
 if(g===8){sfx('shot');sfx('impact',.75,1,.3)}
 if(g>=9){sfx(g===9?'shot':'dig');sfx(t.dpEfeito,1,1,g===9?.24:.17)}
 }
}
})();`)
