function handle(a,i,el,ev){
 if(a==='home'){returnSetup=null;home()}
 else if(a==='bank'){returnSetup=null;bankScreen()}
 else if(a==='history')historyScreen()
 else if(a==='result')results(i)
 else if(a==='help')help()
 else if(a==='close'){if(paused&&page==='play'){close();play(false)}else close()}
 else if(a==='rules')pop(games[m.g][0],'<p>'+games[m.g][2]+'</p><p>Escolha um número livre. Marque a resposta e confirme. A vez passa para a próxima equipe depois de cada jogada.</p>')
 else if(a==='full'){
  try{const op=document.fullscreenElement?document.exitFullscreen():document.documentElement.requestFullscreen();op?.catch(()=>toast('Tela cheia indisponível. Abra o jogo diretamente no navegador.'))}catch{toast('Tela cheia indisponível neste navegador.')}
 }
 else if(a==='sound'){
 toggleSom()
 }
 else if(a==='setup'||a==='savegame')setup(i,a==='savegame')
 else if(a==='downloadall'){
 if(!bank.length){if(isHost)syncDialog();else bankScreen();return}
 pop('Salvar para uso offline','<p>O arquivo terá '+bank.length+' questões, com os respectivos gabaritos e imagens. Use a cópia com o professor e mantenha o arquivo em um aparelho autorizado.</p><p class="muted">Para salvar apenas uma partida, use o botão de baixar do jogo escolhido.</p><div class="actions row">'+btn('close','Cancelar')+btn('saveall','Baixar HTML','download','blue')+'</div>')
 }
 else if(a==='saveall')saveHTML(bank,single,seed.config)
 else if(a==='start')startSetup()
 else if(a==='restart')startMatch()
 else if(a==='pick'){returnSetup=[cfg.g,saveMode];bf={...filtrosIniciais(),...bankPreset,ano:$('ano').value,disc:$('disc').value,hab:chosenSkills.slice(),desc:chosenDesc,nivel:$('nivel').value,p:0};close();bankScreen(false)}
 else if(a==='resetFilters')bankScreen()
 else if(a==='use')useBank()
 else if(a==='select'){filtered().forEach(q=>selected.add(q.id));listBank()}
 else if(a==='clear'){selected.clear();listBank()}
 else if(a==='prev'||a==='nextpage'){bf.p+=a==='prev'?-1:1;listBank();$('listing').scrollIntoView({block:'start'})}
 else if(a==='view'){const q=bank[i];pop(q.ano+'º ano · '+q.disciplina,'<b class="tag">'+e(codigos(q))+'</b>'+questionBody(q,true)+feedback(q,true,'Gabarito comentado')+btn('edit','Editar','edit','minor',i),'preview')}
 else if(a==='edit'||a==='new')editor(a==='new'?-1:i)
 else if(a==='saveq')saveQ(i)
 else if(a==='sync')syncDialog()
 else if(a==='bancoAjuda')pop('Usar suas questões','<p>Use o modelo Word do AfirmePlay (.docx) ou um JSON no formato do exemplo. Clique em <b>Importar Word ou JSON</b> e confira o total e os avisos antes de continuar.</p><p><b>Usar só o arquivo</b> troca o acervo desta sessão. <b>Atualizar e incluir</b> conserva as outras questões e substitui as de mesmo identificador.</p><p>A cópia local funciona sem acesso ao painel. Para guardar as questões, exporte a seleção. Para competir, marque os itens e escolha <b>Desafio ao Vivo</b>.</p><div class="row actions">'+btn('example','Modelo JSON','download')+btn('import','Importar Word ou JSON','upload','blue')+'</div>')
 else if(a==='fetch')fetchBank($('apiAno').value,$('apiDisc').value)
 else if(a==='import'){$('arquivo').value='';$('arquivo').click()}
 else if(a==='example')jsonFile([{id:'exemplo-1',ano:5,disciplina:MAT,habilidade:'EF05MA08',dificuldade:'Básico',descritor:'D20',referencia:'SAEB 5º',foco:'Problemas de multiplicação ou divisão',texto:'São 3 caixas com 5 livros em cada uma.',enunciado:'Quantos livros há ao todo?',alternativas:['8','10','15','20'],gabarito:'C',explicacao:'São três grupos de cinco. 3 × 5 = 15.'}],'Modelo_AfirmePlay')
 else if(a==='export')jsonFile(bank.filter(q=>!selected.size||selected.has(q.id)),'Banco_AfirmePlay')
 else if(a==='legacy'){try{importPreview(waitingForYear,+$('legacyYear').value)}catch(err){pop('Falha na importação','<p>'+e(err.message)+'</p>')}}
 else if(a==='replace')newBank(pending,tipoImportado)
 else if(a==='merge'){
 const merged=new Map(bank.map(q=>[q.id,q]));pending.forEach(q=>merged.set(q.id,q));
 if(merged.size>10000)return pop('Banco muito grande','Selecione até 10.000 questões.');
 newBank([...merged.values()],'Banco combinado')
 }
 else if(a==='restore')pop('Voltar ao acervo inicial','<p>As questões importadas e edições locais serão removidas desta sessão e do armazenamento de edições. Exporte uma cópia antes se quiser conservá-las.</p><div class="actions row">'+btn('close','Cancelar')+btn('reset','Restaurar',null,'danger')+'</div>')
 else if(a==='reset'){write('pessoais',null);newBank(iniciarBanco(),seed.nome)}
 else if(a==='number')openNum(i)
 else if(a==='ans')mark(i)
 else if(a==='confirm')confirmAnswer()
 else if(a==='continue')goOn()
 else if(a==='pause')pause()
 else if(a==='image'){
 const src=el.querySelector('img').getAttribute('src');
 if(dlg.open){const image=el.querySelector('img');image.classList.toggle('expanded');return}
 pop('Imagem da questão','<img class="zoomed" src="'+pic(src)+'" alt="Imagem ampliada da questão">','zoomdlg')
 }
 else if(a==='zoomtext'){large=!large;write('ampliar',large);play(false);toast(large?'Texto ampliado':'Texto normal')}
 else if(a==='resume'){close();if(m)play()}
 else if(a==='leave'){close();paused=false;home()}
 else if(a==='endask')pop('Encerrar partida?',(m.logs.length?'<p>O relatório considerará só as '+m.logs.length+' jogadas concluídas.</p>':'<p>A partida ainda não tem jogadas concluídas. Nenhum resultado será salvo.</p>')+'<div class="row actions">'+btn('resume','Continuar jogando')+btn('finish','Encerrar agora',null,'danger')+'</div>')
 else if(a==='finish'){paused=false;finish()}
 else if(a==='replay')setup(result.g,false,result.config)
 else if(a==='csv')csv()
 else if(a==='print'){const det=[...document.querySelectorAll('main details:not([open])')];det.forEach(d=>d.open=true);window.print();det.forEach(d=>d.open=false)}
 else if(a==='clearhist')pop('Limpar histórico?','<p>Os relatórios deste catálogo serão apagados neste navegador.</p><div class="row actions">'+btn('close','Cancelar')+btn('erase','Limpar',null,'danger')+'</div>')
 else if(a==='erase'){history=[];write('resultados',null);close();historyScreen()}
 else bonusAction(a,i,el,ev)
}
document.addEventListener('click',ev=>{const el=ev.target.closest('button[data-action]');if(!el||el.disabled||!el.isConnected)return;if(['home','bank','history','setup','help','savegame','rules','import','new','pause','av-abrir','av-enviar'].includes(el.dataset.action))sfx('tap',.77);
 handle(el.dataset.action,Number(el.dataset.i),el,ev)});
document.addEventListener('input',ev=>{
 const x=ev.target;
 if(x.id==='busca'){bf.term=x.value;bf.p=0;listBank()}
 if(x.id==='total'){if(x.value&&x.validity.valid)cfg.total=Number(x.value);updateCount()}
});
document.addEventListener('change',async ev=>{
 const x=ev.target;
 if(x.id==='arquivo'&&x.files[0]){
 try{if(x.files[0].size>50000000)throw Error('Limite de 50 MB por arquivo.');const f=x.files[0];if(/\.docx$/i.test(f.name)){
     const r=await lerWordAfirme(f);importPreview(r.questoes,0,r.avisos,'Arquivo Word')
   }else importPreview(JSON.parse((await x.files[0].text()).replace(/^\uFEFF/,'')))}catch(err){pop('Falha na importação','<p>'+e(err instanceof SyntaxError?'O arquivo não contém JSON válido.':err.message)+'</p><p>O banco anterior foi preservado.</p>')}
 }
 if(x.id==='teams'){cfg.n=Number(x.value);changeNames();updateCount()}
 if(['ano','disc','nivel'].includes(x.id)){refreshSkills();updateCount(true)}
 if(x.id==='descritor'){chosenDesc=x.value;refreshSkills();updateCount(true)}
 if(x.classList.contains('sk')){updateCount(true);refreshDesc()}
 if(x.id==='fhab'||x.id==='fdesc'){
   if(x.id==='fhab')bf.hab=JSON.parse(x.value);else bf.desc=x.value;
   bf.p=0;refreshBankMatrix();listBank()
 }
 if(['fano','fdisc','forig','fnivel'].includes(x.id)){bf.nivel=$('fnivel').value;bf.ano=$('fano').value;bf.disc=$('fdisc').value;bf.origem=$('forig').value;bf.p=0;refreshBankMatrix();listBank()}
 if(x.hasAttribute('data-q')){const id=bank[+x.dataset.q].id;if(x.checked)selected.add(id);else selected.delete(id);listBank()}
});
dlg.addEventListener('cancel',ev=>{if(paused&&page==='play'){ev.preventDefault();close();play(false)}});
document.addEventListener('keydown',ev=>{
 if(page!=='play'||dlg.open||ev.repeat||ev.altKey||ev.ctrlKey||ev.metaKey)return;
 if(ev.key==='Escape'){ev.preventDefault();pause();return}
 if(m.fase==='ask'){let i=ABC.indexOf(ev.key.toUpperCase());if(i>=0&&i<m.qs[m.turn.idx].alternativas.length)mark(i)}
});
window.addEventListener('pagehide',()=>{calar();if(m){stopClock();persist()}});
window.addEventListener('pageshow',ev=>{if(ev.persisted&&page==='play'&&!paused)runClock()});
const params=new URLSearchParams(location.search);
home();
if(isHost&&/^https?:$/.test(location.protocol)){syncDialog();
const ano=params.get('ano')||'',d=params.get('disciplina')||'',disc=d==='Português'?LP:d;
$('apiAno').value=ano;$('apiDisc').value=disc;
if($('apiAno').value!==ano||$('apiDisc').value!==disc)$('syncmsg').textContent='Ano ou componente inválido. Selecione o filtro desejado.';
else fetchBank(ano,disc)}
else if(isHost&&!bank.length){bankScreen();syncDialog()}
