const baseNames=['Azul','Vermelho','Verde','Laranja','Roxo','Turquesa','Rosa','Prata'];
let cfg={},pool=[],chosenSkills=[],chosenDesc='',bankPreset=null,saveMode=false,createRequest=null;
const numfield=(label,id,v,min,max)=>'<label class="field">'+label+'<input type="number" id="'+id+'" min="'+min+'" max="'+max+'" value="'+e(v)+'"></label>';
function names(n,values){return range(n).map(i=>'<label class="field">Equipe '+(i+1)+'<input id="tm'+i+'" maxlength="30" style="border-left:5px solid '+colors[i]+'" value="'+e(values?.[i]||baseNames[i])+'"></label>').join('')}
function setup(g,save=false,preset=null){
 if(!bank.length){returnSetup=[g,save];bankScreen();syncDialog();return}
 returnSetup=null;
 bankPreset=page==='bank'&&!selected.size?{...bf}:null;
 const term=normalize(bankPreset?.term?.trim());
 pool=bank.filter(q=>(!selected.size||selected.has(q.id))&&
  (!bankPreset?.origem||(q.origem||source)===bankPreset.origem)&&
  (!term||normalize([q.id,codigos(q,true),q.texto,q.enunciado,q.tema].join(' ')).includes(term)));
 const yrs=years(pool),def=preset||seed.config||{};
 if(!yrs.length){if(selected.size){selected.clear();return setup(g,save)}return toast('Ajuste os filtros para encontrar questões.')}
 saveMode=save;chosenSkills=bankPreset?.hab||def.habilidades||[];chosenDesc=bankPreset?.desc||def.filtroDescritor||'';
 cfg={g,n:def.n||2,ano:selected.size||def.ano===''?'':yrs.includes(+def.ano)?+def.ano:yrs.includes(5)?5:yrs[0],disc:selected.size?'':def.disc||'',total:Math.min(pool.length,def.total||10),tempo:def.tempo??60,names:def.names||baseNames,gol:def.gol??10,defesa:def.defesa??3};
 if(bankPreset){cfg.ano=bankPreset.ano;cfg.disc=bankPreset.disc}
 const rules='<div class="note" style="border-left:4px solid '+games[g][3]+'">'+games[g][2]+'</div>';
 pop((save?'Baixar • ':'')+games[g][0],rules+
 (selected.size?'<p class="hint">Seleção manual de '+selected.size+(selected.size===1?' questão do banco.':' questões do banco.')+'</p>':
 (term||bankPreset?.origem)?'<p class="hint">Filtro do banco · '+e([bankPreset.origem,bankPreset.term].filter(Boolean).join(' · '))+'</p>':'')+
 '<div class="fields">'+field('Ano escolar','ano',opt('','Todos os anos',cfg.ano)+yearOptions(yrs,cfg.ano))+field('Componente','disc',discOptions(cfg.disc))+'</div>'+
 field('Nível de aprendizagem','nivel',opcNivel(pool,bankPreset?.nivel||def.nivel||''))+field('Descritor e matriz','descritor','','aria-describedby="descInfo"')+'<div class="matriz-info" id="descInfo" hidden></div>'+
 '<details id="skbox"><summary id="sktitle">Habilidades</summary><div id="skills"></div></details>'+
 '<div class="three">'+field('Participantes','teams',range(8).map(i=>opt(i+1,i===0?'Individual':i+1+' equipes',cfg.n)).join(''))+numfield('Questões','total',cfg.total,1,40)+field('Tempo por questão','time',[0,15,30,45,60,90,120,180].map(v=>opt(v,v?v+' segundos':'Sem limite',cfg.tempo)).join(''))+'</div>'+
 '<div class="fields" id="names">'+names(cfg.n,cfg.names)+'</div>'+
 '<label class="field">Turma ou escola (opcional)<input id="turma" maxlength="80" placeholder="Ex. 5º ano A • Manhã" value="'+e(def.turma??'')+'"></label>'+
 (g===0?'<details><summary>Pontuação da Copa</summary><div class="two">'+numfield('Gol','gol',cfg.gol,0,1000)+numfield('Defesa','defesa',cfg.defesa,0,1000)+'</div></details>':'')+
 '<div id="aviso" class="muted"></div><div class="error" id="problem" role="alert"></div>'+
 (save?'<p class="note">O HTML levará as questões sorteadas, as imagens e os gabaritos para correção offline. Guarde a cópia com o professor.</p>':'')+
 '<div class="row between actions">'+btn('pick','Selecionar questões','list','minor')+btn('start',save?'Baixar HTML':'Iniciar partida',save?'download':'play','blue','','id="startGame"')+'</div>','setup');
 refreshSkills();updateCount(true)
}
function basePool(){return pool.filter(q=>porNivel(q,$('nivel').value)&&(!$('ano').value||q.ano==$('ano').value)&&(!$('disc').value||q.disciplina===$('disc').value))}
function playable(){return basePool().filter(q=>incluiDesc(q,chosenDesc)&&porHabilidade(q,chosenSkills))}
function refreshDesc(){
 const base=basePool(),validas=new Set(base.map(q=>q.habilidade));
 chosenSkills=chosenSkills.filter(h=>validas.has(h));
 chosenDesc=listaDesc(base.filter(q=>porHabilidade(q,chosenSkills)),$('descritor'),chosenDesc,$('descInfo'))
}
function refreshSkills(){
 refreshDesc();
 const counts=new Map();
 basePool().filter(q=>incluiDesc(q,chosenDesc)).forEach(q=>counts.set(q.habilidade,1+(counts.get(q.habilidade)||0)));
 chosenSkills=chosenSkills.filter(h=>counts.has(h));
 $('skills').innerHTML='<p class="muted">Marque uma ou mais. Deixe em branco para incluir todas.</p><div class="skilllist">'+[...counts].sort((a,b)=>a[0].localeCompare(b[0],'pt-BR')).map(([s,c])=>'<label class="check wrap"><input type="checkbox" class="sk" value="'+e(s)+'" '+(chosenSkills.includes(s)?'checked':'')+'>'+e(s)+' ('+c+')</label>').join('')+'</div>'
}
function updateCount(fit=false){
 chosenSkills=[...dlg.querySelectorAll('.sk:checked')].map(el=>el.value);
 $('sktitle').textContent='Habilidades · '+(chosenSkills.length===1?chosenSkills[0]:chosenSkills.length?chosenSkills.length+' selecionadas':'Todas');
 const qs=playable(),n=+$('teams').value,max=Math.min(qs.length,40);
 if(fit){
   // Limitar a partida ao recorte sem perder o pedido original ao reabrir o filtro.
   $('total').value=Math.max(1,Math.min(max,cfg.total||10));
   const equipes=max?Math.min(max,cfg.n):cfg.n;
   if(equipes!==n){$('teams').value=equipes;changeNames()}
 }
 const total=+$('total').value,lim=+$('teams').value;
 $('aviso').innerHTML='<b>'+qs.length+(qs.length===1?' questão disponível':' questões disponíveis')+'</b> · até '+max+' por partida, sem repetição.'+(total%lim&&total>=lim?'<div class="hint">Algumas equipes terão uma jogada a mais. Para igualar as chances, escolha um múltiplo de '+lim+'.</div>':'');
 let bad=(!max?'Não há itens para esse filtro.':!Number.isInteger(total)||total<1||total>max?'Escolha de 1 a '+max+' questões.':total<lim?'Escolha pelo menos uma questão por equipe.':'');
 $('problem').textContent=bad;$('startGame').disabled=!!bad;return !bad
}
function changeNames(){
 const v=range(8).map(i=>$('tm'+i)?.value??cfg.names[i]);cfg.names=v;
 $('names').innerHTML=names(+$('teams').value,v)
}
function sample(qs,n){
 const a=shuffle(qs.filter(q=>q.disciplina===LP)),b=shuffle(qs.filter(q=>q.disciplina===MAT));
 const take=Math.min(a.length,Math.max(n-b.length,Math.floor(n/2)+(n%2?rnd(2):0)));
 return shuffle([...semRepetirTextos(a,take),...semRepetirTextos(b,n-take)])
}
function startSetup(){
 if(!updateCount())return;
 const n=+$('teams').value, tnames=range(n).map(i=>$('tm'+i).value.trim());
 if(tnames.some(s=>!s)||uniq(tnames.map(normalize)).length!==n){$('problem').textContent='Use nomes diferentes e não deixe equipes sem nome.';return}
 const gol=Number($('gol')?.value??10),defesa=Number($('defesa')?.value??3);
 if(cfg.g===0&&(![$('gol'),$('defesa')].every(x=>x.value!==''&&x.validity.valid)||gol<=defesa)){$('problem').textContent='Use pontos inteiros de 0 a 1.000. O gol deve valer mais que a defesa.';return}
 const c={g:cfg.g,n,names:tnames,turma:$('turma').value.trim(),ano:$('ano').value,disc:$('disc').value,habilidades:chosenSkills.slice(),filtroDescritor:chosenDesc,nivel:$('nivel').value,total:+$('total').value,tempo:+$('time').value,gol,defesa};
 const qs=sample(playable(),c.total);
 if(saveMode){saveHTML(qs,c.g,c);return}
 requestMatch(c,qs);
}
function requestMatch(c,qs){
 createRequest={c,qs};
 if(m)return pop('Já existe uma partida','<p>Você pode continuar a partida em andamento ou substituí-la. Ao substituir, as jogadas dessa partida serão descartadas.</p><div class="row actions">'+btn('resume','Retomar partida','play')+btn('restart','Substituir','resume','danger')+'</div>');
 startMatch()
}
function startMatch(){
 const {c,qs}=createRequest;close();createRequest=null;
 m={...c,qs,first:rnd(c.n),logs:[],fase:'board',turn:null,started:Date.now(),from:source};
 sfx(c.g===2?'engine':'start',c.g===2?.55:1);play()
}
