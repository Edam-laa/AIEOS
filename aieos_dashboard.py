"""AIEOS desktop gateway. Local UI, one active job, explicit cloud consent.
Add beside existing AIEOS modules. No dependency installation or config edits.
"""
import argparse
import json
import math
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import tempfile
import threading
import tomllib
import unittest
import uuid

ROOT = Path(__file__).resolve().parent
REGISTRY = ROOT / 'aieos_projects.json'
NAME = re.compile(r'[\w .-]{1,80}', re.UNICODE)
SECRET = re.compile(r'secret|credential|password|token|private_key|auth', re.I)
SUFFIXES = {'.md','.txt','.py','.json','.csv','.yaml','.yml','.toml'}


def load_projects(path=REGISTRY, root=ROOT):
    path = Path(path)
    if not path.exists():
        return {'AIEOS': str(root.resolve())}
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or not data or any(not isinstance(k,str) or not NAME.fullmatch(k) or not isinstance(v,str) or not Path(v).is_absolute() for k,v in data.items()):
        raise ValueError('Registre invalide; aucun remplacement automatique')
    return data


def register_project(name, directory, path=REGISTRY, root=ROOT):
    name = name.strip()
    if not NAME.fullmatch(name):
        raise ValueError('Nom de projet invalide')
    directory = Path(directory).resolve(strict=True)
    if not directory.is_dir():
        raise ValueError('Sélectionner un dossier')
    data = load_projects(path,root)
    if name in data and Path(data[name]).resolve() != directory:
        raise ValueError('Nom déjà utilisé pour un autre dossier')
    data[name] = str(directory)
    path = Path(path)
    tmp = path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with tmp.open('x',encoding='utf-8') as f:
            json.dump(data,f,ensure_ascii=False,indent=2)
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if tmp.exists(): tmp.unlink()
    return data


def split_names(text):
    return [x.strip().replace('\\','/') for x in re.split(r'[;\n]',text) if x.strip()]


def context_preview(root, names):
    root = Path(root).resolve(strict=True)
    if len(names)>20 or len({n.casefold() for n in names})!=len(names):
        raise ValueError('20 fichiers distincts maximum')
    rows=[]
    for name in names:
        p=Path(name)
        if p.is_absolute() or p.drive or '..' in p.parts or any(x.startswith('.') for x in p.parts):
            raise ValueError('Chemin relatif non autorisé: '+name)
        target=(root/p).resolve(strict=True)
        if target != root/p or not target.is_file() or target.suffix.lower() not in SUFFIXES or SECRET.search(target.name):
            raise ValueError('Fichier non admissible: '+name)
        rows.append({'path':name,'bytes':target.stat().st_size})
    return rows


def capability_inventory(project, home=None):
    """Names only; discovery is not activation or proof of usability."""
    home=Path.home() if home is None else Path(home)
    codex=Path(os.environ.get('CODEX_HOME',str(home/'.codex'))) if home==Path.home() else home/'.codex'
    project=Path(project)
    result={'skills':[],'custom_agents':[],'mcp_configured':[],'warnings':[]}
    for scope,base in [('user/.agents',home/'.agents'/'skills'),('user/codex',codex/'skills'),('project/.agents',project/'.agents'/'skills'),('project/codex',project/'.codex'/'skills')]:
        try:
            if base.is_dir():
                result['skills'] += [{'name':p.name,'scope':scope} for p in sorted(base.iterdir()) if p.is_dir() and (p/'SKILL.md').is_file()]
        except OSError: result['warnings'].append('Inventaire incomplet: '+scope)
    for scope,base in [('user',codex/'agents'),('project',project/'.codex'/'agents')]:
        try:
            if base.is_dir():
                result['custom_agents'] += [{'name':p.stem,'scope':scope} for p in sorted(base.glob('*.toml')) if p.is_file()]
        except OSError: result['warnings'].append('Agents non lisibles: '+scope)
    cfg=codex/'config.toml'
    try:
        if cfg.is_file():
            with cfg.open('rb') as f: data=tomllib.load(f)
            for name,record in data.get('mcp_servers',{}).items():
                if isinstance(record,dict): result['mcp_configured'].append({'name':name,'enabled':record.get('enabled',True) is not False})
    except (OSError,ValueError,AttributeError): result['warnings'].append('Configuration MCP non lisible')
    result['limits']='Inventaire indicatif uniquement; aucun skill, MCP ou sous-agent activé par cette interface. Aucun contenu de config affiché.'
    return result


def argv(module,*args,base=ROOT):
    if module not in ('aieos.py','aieos_mission.py','aieos_planner.py','aieos_coding.py'):
        raise ValueError('Module non autorisé')
    return [sys.executable,str(base/module),*map(str,args)]


def estimate_value(value):
    v=float(value)
    if not math.isfinite(v) or not 0<v<=90: raise ValueError('Estimation requise entre 0 et 90 %, strictement positive')
    return str(v)


def mission_command(mode,project,root,prompt,files,tests=(),includes=(),estimate='',approved=False,base=ROOT):
    if not NAME.fullmatch(project) or not prompt.strip() or len(prompt)>12000: raise ValueError('Projet et prompt requis (12 000 caractères max)')
    root=Path(root).resolve(strict=True)
    files=list(files); tests=list(tests); includes=list(includes)
    context_preview(root,files+tests+includes)
    common=['--project',project,'--root',str(root),'--prompt',prompt]
    if mode=='coding':
        if not approved: raise ValueError('Autorisation Codex requise')
        if not files or not tests: raise ValueError('Fichiers à modifier et tests indépendants requis')
        if any(not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,79}\.py',n) for n in files+tests+includes) or any(not n.startswith('test_') for n in tests): raise ValueError('Coding Executor: fichiers Python à la racine, tests test_*.py')
        args=common+['--estimate',estimate_value(estimate),'--approve-codex']
        for flag,items in [('--edit',files),('--test',tests),('--include',includes)]:
            for n in items: args += [flag,n]
        return argv('aieos_coding.py','run',*args,base=base)
    if tests or includes: raise ValueError('Tests et dépendances réservés au mode développement')
    args=common
    for f in files: args += ['--file',f]
    if mode=='plan': return argv('aieos_planner.py','plan',*args,base=base)
    if mode=='first-line':
        if len(files)!=1: raise ValueError('Choisir exactement un fichier')
        args += ['--engine','python','--first-line']
    elif mode in ('auto','local'):
        args += ['--engine',mode]
    elif mode=='codex':
        if not approved: raise ValueError('Autorisation Codex requise')
        if len(files)!=1 or '/' in files[0]: raise ValueError('Codex lecture: un seul fichier à la racine')
        args += ['--engine','codex','--estimate',estimate_value(estimate),'--approve-codex']
    else: raise ValueError('Mode inconnu')
    return argv('aieos_mission.py','run',*args,base=base)


def plan_command(ident,synthesis='',retry='',base=ROOT):
    if not re.fullmatch('[0-9a-f]{32}',ident): raise ValueError('ID de plan invalide')
    args=['run-analysis',ident]
    for flag,v in [('--synthesize',synthesis),('--retry-local',retry)]:
        if v:
            if not re.fullmatch(r'T[1-5]',v): raise ValueError('ID de tâche attendu: T1 à T5')
            args += [flag,v]
    return argv('aieos_planner.py',*args,base=base)


def parse_output(stdout):
    try: return json.JSONDecoder().raw_decode(stdout.lstrip())[0]
    except (ValueError,TypeError): return None


def summarize(data):
    if not isinstance(data,dict): return json.dumps(data,ensure_ascii=False,indent=2) if data is not None else ''
    lines=[]
    for key in ('mission_id','plan_id','job_id','project','engine','status','cloud_execution_attempted','reason','error','originals_unchanged'):
        if key in data: lines.append(f'{key}: {data[key]}')
    for t in data.get('tasks',[]):
        lines.append(f"\n{t.get('id')} | {t.get('engine')} | {t.get('status')} | {t.get('goal')}")
        lines.append('Dépendances: '+', '.join(t.get('depends_on',[])))
        if t.get('analysis',{}).get('answer'): lines.append(t['analysis']['answer'])
        if t.get('error'): lines.append(t['error'])
    result=data.get('result',data)
    if isinstance(result,dict):
        if result.get('answer'): lines.append('\n'+str(result['answer']))
        local=result.get('local_result') or {}
        for attempt in local.get('attempts',[]):
            if attempt.get('answer'): lines.append('\n'+attempt['answer'])
            if any(isinstance(e.get('result'),dict) and e['result'].get('truncated') for e in attempt.get('evidence',[])): lines.append('Attention: lecture partielle.')
        if result.get('reason'): lines.append(str(result['reason']))
        if result.get('usage'): lines.append('Usage: '+json.dumps(result['usage']))
    if data.get('codex',{}).get('answer'): lines.append('\n'+data['codex']['answer'])
    if data.get('tests_after'): lines.append('Tests: '+str(data['tests_after']['test_count'])+'; réussis='+str(data['tests_after']['passed']))
    if data.get('changed_files'): lines.append('Candidats (non intégrés): '+', '.join(data['changed_files']))
    if not lines: return json.dumps(data,ensure_ascii=False,indent=2)
    return '\n'.join(lines)


class Dashboard:
    def __init__(self,window):
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox, simpledialog, font
        self.tk,self.ttk,self.fd,self.msg,self.ask=tk,ttk,filedialog,messagebox,simpledialog
        self.window=window; self.projects=load_projects(); self.busy=False; self.events=queue.Queue(); self.last=None; self.raw=''
        bg='#101216'; panel='#181b21'; raised='#232730'; ink='#eef0f4'; muted='#a0a7b4'; accent='#a7e8ce'; edge='#313741'
        self.palette=(bg,panel,raised,ink,muted,accent,edge)
        fonts=set(font.families(window)); family=next((n for n in ('Segoe UI Variable Text','Segoe UI','Inter','DejaVu Sans') if n in fonts),'TkDefaultFont')
        mono=next((n for n in ('Cascadia Code','Consolas','DejaVu Sans Mono') if n in fonts),'TkFixedFont')
        window.title('AIEOS · Mission Control'); window.geometry('1440x880'); window.minsize(1080,820)
        window.configure(bg=bg); window.protocol('WM_DELETE_WINDOW',self.close)
        style=ttk.Style(window); style.theme_use('clam')
        style.configure('.',background=panel,foreground=ink,font=(family,10),bordercolor=edge,lightcolor=edge,darkcolor=edge,troughcolor=bg)
        style.configure('TFrame',background=panel); style.configure('Shell.TFrame',background=bg); style.configure('Raised.TFrame',background=raised)
        style.configure('TLabel',background=panel,foreground=ink)
        style.configure('Muted.TLabel',foreground=muted,font=(family,9))
        style.configure('Micro.TLabel',foreground=muted,font=(family,8,'bold'))
        style.configure('Heading.TLabel',font=(family,22,'bold'))
        style.configure('Section.TLabel',font=(family,12,'bold'))
        style.configure('Small.TLabel',font=(family,9))
        style.configure('Accent.TLabel',foreground=accent,font=(family,9,'bold'))
        style.configure('TButton',background=raised,foreground=ink,padding=(12,7),borderwidth=0,relief='flat',width=0)
        style.map('TButton',background=[('active','#343b46'),('pressed','#29323a')],foreground=[('disabled',muted)])
        style.configure('Primary.TButton',background=accent,foreground='#10251e',font=(family,10,'bold'),padding=(18,10))
        style.map('Primary.TButton',background=[('disabled','#3b4844'),('active','#c5f5df'),('pressed','#8dccb3')],foreground=[('disabled',muted)])
        style.configure('Nav.TButton',anchor='w',padding=(13,11),background=panel,foreground=muted)
        style.configure('Selected.Nav.TButton',anchor='w',padding=(13,11),background='#293b36',foreground=accent,font=(family,10,'bold'))
        style.configure('TEntry',fieldbackground=bg,foreground=ink,insertcolor=ink,padding=8)
        style.configure('TCombobox',fieldbackground=bg,background=raised,foreground=ink,arrowcolor=muted,padding=7)
        style.map('TCombobox',fieldbackground=[('readonly',bg),('disabled',raised)],foreground=[('readonly',ink),('disabled',muted)],selectbackground=[('readonly',bg)],selectforeground=[('readonly',ink)])
        window.option_add('*TCombobox*Listbox.background',raised); window.option_add('*TCombobox*Listbox.foreground',ink)
        window.option_add('*TCombobox*Listbox.selectBackground','#293b36'); window.option_add('*TCombobox*Listbox.selectForeground',accent)
        style.configure('Vertical.TScrollbar',background=raised,arrowcolor=muted,borderwidth=0,arrowsize=10)
        def text_area(parent,height=5,state='normal',output=False):
            w=tk.Text(parent,height=height,wrap='word',state=state,bg=bg,fg=ink,insertbackground=accent,selectbackground='#34594d',selectforeground='#ffffff',relief='flat',borderwidth=0,highlightthickness=1,highlightbackground=edge,highlightcolor=accent,padx=14,pady=12,font=(family,10 if output else 11),spacing1=3,spacing3=4,undo=not output)
            return w
        def label(parent,text,kind='TLabel',**kw): return ttk.Label(parent,text=text,style=kind,**kw)
        def rule(parent):
            tk.Frame(parent,bg=edge,height=1).pack(fill='x',pady=14)
        outer=ttk.Frame(window,style='Shell.TFrame'); outer.pack(fill='both',expand=True)
        outer.columnconfigure(1,weight=1); outer.rowconfigure(0,weight=1)
        side=ttk.Frame(outer,padding=(17,22),width=222); side.grid(row=0,column=0,sticky='nsw'); side.grid_propagate(False); side.pack_propagate(False)
        brand=ttk.Frame(side); brand.pack(fill='x')
        logo=tk.Canvas(brand,width=38,height=38,bg=panel,highlightthickness=0); logo.pack(side='left',padx=(0,10)); logo.create_rectangle(3,3,35,35,fill=accent,outline=''); logo.create_line(10,26,19,10,28,26,fill='#10251e',width=3); logo.create_line(14,21,24,21,fill='#10251e',width=3)
        brandtext=ttk.Frame(brand); brandtext.pack(side='left'); label(brandtext,'AIEOS','Section.TLabel').pack(anchor='w'); label(brandtext,'MISSION CONTROL','Micro.TLabel').pack(anchor='w')
        rule(side)
        label(side,'ESPACE DE TRAVAIL','Micro.TLabel').pack(anchor='w',pady=(4,8))
        self.project=tk.StringVar(value='AIEOS' if 'AIEOS' in self.projects else next(iter(self.projects)))
        self.combo=ttk.Combobox(side,textvariable=self.project,values=list(self.projects),state='readonly',width=18); self.combo.pack(fill='x'); self.combo.bind('<<ComboboxSelected>>',self.project_changed)
        ttk.Button(side,text='+  Ajouter un projet',command=self.add_project).pack(fill='x',pady=(8,24))
        label(side,'WORKFLOW','Micro.TLabel').pack(anchor='w',pady=(0,7))
        self.nav={}; self.pages={}
        main=ttk.Frame(outer,style='Shell.TFrame',padding=(20,16)); main.grid(row=0,column=1,sticky='nsew'); main.columnconfigure(0,weight=1); main.rowconfigure(1,weight=3,minsize=360); main.rowconfigure(2,weight=2,minsize=185); self.main=main
        header=ttk.Frame(main,style='Shell.TFrame'); header.grid(row=0,column=0,sticky='ew',pady=(0,16))
        headleft=tk.Frame(header,bg=bg); headleft.pack(side='left',fill='x',expand=True)
        self.page_title=tk.Label(headleft,text='Nouvelle mission',font=(family,22,'bold'),bg=bg,fg=ink,anchor='w'); self.page_title.pack(fill='x')
        self.root_label=tk.Label(headleft,text='',font=(family,9),bg=bg,fg=muted,anchor='w'); self.root_label.pack(fill='x',pady=(5,0))
        self.header_status=tk.Label(header,text='●  Prêt',bg='#20362f',fg=accent,font=(family,9,'bold'),padx=12,pady=7); self.header_status.pack(side='right',anchor='n',padx=(8,0))
        page_host=ttk.Frame(main,style='Shell.TFrame'); page_host.grid(row=1,column=0,sticky='nsew',pady=(0,14)); page_host.rowconfigure(0,weight=1); page_host.columnconfigure(0,weight=1)
        for key,title in [('mission','01   Nouvelle mission'),('history','02   Plans et historique'),('caps','03   Capacités & quotas')]:
            self.nav[key]=ttk.Button(side,text=title,style='Nav.TButton',command=lambda k=key:self.switch_page(k)); self.nav[key].pack(fill='x',pady=3)
            self.pages[key]=ttk.Frame(page_host,style='Shell.TFrame' if key=='mission' else 'TFrame',padding=0 if key=='mission' else 20); self.pages[key].grid(row=0,column=0,sticky='nsew')
        footer=ttk.Frame(side); footer.pack(side='bottom',fill='x'); rule(footer)
        label(footer,'●  Exécution locale','Accent.TLabel').pack(anchor='w')
        label(footer,'1 mission à la fois\nCodex sur confirmation','Muted.TLabel',justify='left').pack(anchor='w',pady=(6,0))
        label(footer,'AIEOS  /  MISSION STUDIO','Micro.TLabel').pack(anchor='w',pady=(16,0))
        job=self.pages['mission']; hist=self.pages['history']; caps=self.pages['caps']
        job.columnconfigure(0,weight=3); job.columnconfigure(1,weight=2,minsize=300); job.rowconfigure(0,weight=1)
        compose=ttk.Frame(job,padding=18); compose.grid(row=0,column=0,sticky='nsew',padx=(0,12))
        config=ttk.Frame(job,padding=16); config.grid(row=0,column=1,sticky='nsew')
        label(compose,'01 / BRIEF','Micro.TLabel').pack(anchor='w'); label(compose,'Que veux-tu accomplir ?','Section.TLabel').pack(anchor='w',pady=(4,3))
        label(compose,'Décris le résultat attendu, les contraintes et les livrables.','Muted.TLabel',wraplength=450).pack(anchor='w',pady=(0,12))
        self.prompt=text_area(compose,4); self.prompt.pack(fill='both',expand=True)
        info=ttk.Frame(compose); info.pack(fill='x',pady=(6,0)); label(info,'Ctrl + Entrée pour exécuter','Muted.TLabel').pack(side='left')
        self.prompt_count=tk.StringVar(value='0 / 12 000'); ttk.Label(info,textvariable=self.prompt_count,style='Muted.TLabel').pack(side='right')
        def count(_=None):
            if self.prompt.edit_modified():
                n=len(self.prompt.get('1.0','end-1c')); self.prompt_count.set(f'{n:,} / 12 000'.replace(',',' ')); self.prompt.edit_modified(False)
        self.prompt.bind('<<Modified>>',count)
        self.prompt.bind('<Control-Return>',lambda e:(self.submit(),'break')[1])
        self.actions=ttk.Frame(compose); self.actions.pack(fill='x',pady=(12,0))
        ttk.Button(self.actions,text='Effacer',command=lambda:self.prompt.delete('1.0','end') if self.guard() else None).pack(side='left')
        self.submit_button=ttk.Button(self.actions,text='Exécuter la mission  →',style='Primary.TButton',command=self.submit); self.submit_button.pack(side='right')
        label(config,'02 / CONFIGURATION','Micro.TLabel').pack(anchor='w'); label(config,'Moteur & contexte','Section.TLabel').pack(anchor='w',pady=(4,10))
        self.mode=tk.StringVar(value='auto'); self.estimate=tk.StringVar(value='5')
        modes={'auto':'Auto / local','plan':'Plan local','first-line':'Python : première ligne','codex':'Codex : lecture','coding':'Codex : développement'}
        self.mode_display=tk.StringVar(value=modes['auto']); label(config,'Mode d’exécution','Small.TLabel').pack(anchor='w',pady=(0,4))
        engine=ttk.Combobox(config,values=list(modes.values()),textvariable=self.mode_display,state='readonly'); engine.pack(fill='x'); engine.bind('<<ComboboxSelected>>',lambda e:self.mode.set(next(k for k,v in modes.items() if v==self.mode_display.get())))
        self.mode_hint=tk.StringVar(); ttk.Label(config,textvariable=self.mode_hint,style='Muted.TLabel',wraplength=270).pack(anchor='w',pady=(5,9))
        self.file_vars={}; self.file_rows={}
        for key,title in [('files','Fichiers autorisés / à modifier'),('tests','Tests indépendants'),('includes','Dépendances')]:
            row=ttk.Frame(config); row.pack(fill='x',pady=(4,0)); self.file_rows[key]=row
            label(row,title,'Small.TLabel').pack(anchor='w'); entryrow=ttk.Frame(row); entryrow.pack(fill='x',pady=(3,0)); var=tk.StringVar(); self.file_vars[key]=var
            ttk.Entry(entryrow,textvariable=var,width=10).pack(side='left',fill='x',expand=True); ttk.Button(entryrow,text='Choisir…',command=lambda k=key:self.pick(k)).pack(side='right',padx=(6,0))
        self.estimate_box=ttk.Frame(config); label(self.estimate_box,'Estimation Codex (%)','Small.TLabel').pack(side='left'); ttk.Entry(self.estimate_box,textvariable=self.estimate,width=5).pack(side='right')
        self.context_actions=ttk.Frame(config); self.context_actions.pack(fill='x',side='bottom',pady=(8,0))
        ttk.Button(self.context_actions,text='Vérifier le contexte',command=self.preview).pack(fill='x')
        self.mode.trace_add('write',self.mode_changed); self.mode_changed()
        label(hist,'01 / REPRISE','Micro.TLabel').pack(anchor='w'); label(hist,'Reprendre un plan','Section.TLabel').pack(anchor='w',pady=(4,12))
        self.plan=tk.StringVar(); self.synthesis=tk.StringVar(); self.retry=tk.StringVar()
        for name,var in [('Identifiant du plan',self.plan),('Synthèse (ex. T3, facultatif)',self.synthesis),('Reprendre tâche locale (facultatif)',self.retry)]:
            row=ttk.Frame(hist); row.pack(fill='x',pady=5); label(row,name,width=34).pack(side='left'); ttk.Entry(row,textvariable=var).pack(side='left',fill='x',expand=True)
        row=ttk.Frame(hist); row.pack(fill='x',pady=8)
        ttk.Button(row,text='Exécuter analyse locale',style='Primary.TButton',command=self.run_plan).pack(side='left'); ttk.Button(row,text='Ouvrir le plan',command=self.open_plan).pack(side='left',padx=8)
        rule(hist); label(hist,'02 / JOURNAL','Micro.TLabel').pack(anchor='w'); label(hist,'Consulter les résultats','Section.TLabel').pack(anchor='w',pady=(4,8))
        row=ttk.Frame(hist); row.pack(fill='x')
        ttk.Button(row,text='Dernières missions',command=lambda:self.start(argv('aieos_mission.py','list','--limit','20'))).pack(side='left'); ttk.Button(row,text='Plans et jobs',command=self.history).pack(side='left',padx=8); ttk.Button(row,text='Ouvrir un rapport',command=self.open_receipt).pack(side='left')
        label(hist,'Les tâches cloud d’un plan nécessitent une autorisation distincte.','Muted.TLabel').pack(anchor='w',pady=8)
        label(caps,'RESSOURCES','Micro.TLabel').pack(anchor='w'); label(caps,'Intégrations et contrôle des ressources','Section.TLabel').pack(anchor='w',pady=(4,12))
        for title,desc,command in [('Skills, MCP et agents','Inventaire des capacités configurées, sans activation.',self.capabilities),('Quotas Codex','Lecture des fenêtres de quota, sans inférence.',lambda:self.start(argv('aieos.py','quota'))),('Contexte sélectionné','Aperçu des fichiers et de leur taille, sans transmission.',self.preview)]:
            row=ttk.Frame(caps); row.pack(fill='x',pady=8); ttk.Button(row,text=title,command=command,width=23).pack(side='left'); label(row,desc,'Muted.TLabel',wraplength=420).pack(side='left',padx=12)
        label(caps,'Les fichiers sélectionnés ne constituent pas une frontière de sécurité pour Codex.','Muted.TLabel',wraplength=700).pack(anchor='w',pady=10)
        result=ttk.Frame(main,padding=(16,12)); result.grid(row=2,column=0,sticky='nsew')
        line=ttk.Frame(result); line.pack(fill='x',pady=(0,8)); left=ttk.Frame(line); left.pack(side='left'); label(left,'03 / SORTIE','Micro.TLabel').pack(anchor='w'); label(left,'Journal de mission','Section.TLabel').pack(anchor='w')
        self.status=tk.StringVar(value='Prêt'); ttk.Label(line,textvariable=self.status,style='Muted.TLabel').pack(side='left',padx=14)
        ttk.Button(line,text='Rapport brut',command=self.show_raw).pack(side='right'); ttk.Button(line,text='Diff candidat',command=self.show_diff).pack(side='right',padx=6); ttk.Button(line,text='Copier',command=self.copy_output).pack(side='right')
        body=ttk.Frame(result); body.pack(fill='both',expand=True); self.output=text_area(body,5,'disabled',output=True); sb=ttk.Scrollbar(body,orient='vertical',command=self.output.yview,style='Vertical.TScrollbar'); self.output.configure(yscrollcommand=sb.set); sb.pack(side='right',fill='y'); self.output.pack(side='left',fill='both',expand=True)
        self.output.tag_configure('title',foreground=accent,font=(family,11,'bold')); self.output.tag_configure('meta',foreground=muted,font=(mono,9)); self.output.tag_configure('heading',foreground=ink,font=(family,11,'bold'))
        self.project_changed(); self.switch_page('mission'); self.render('AIEOS est prêt.\n\nDécris une mission, sélectionne le moteur et les fichiers nécessaires.\nLes résultats, erreurs et preuves d’exécution apparaîtront ici.'); window.after(100,self.poll)

    def switch_page(self,key):
        self.pages[key].tkraise()
        titles={'mission':'Nouvelle mission','history':'Plans et historique','caps':'Contexte et capacités'}
        self.page_title.config(text=titles[key])
        for name,button in self.nav.items(): button.configure(style='Selected.Nav.TButton' if name==key else 'Nav.TButton')

    def mode_changed(self,*_):
        mode=self.mode.get()
        hints={'auto':'Routage local. Aucun appel Codex automatique.', 'plan':'Décomposer la mission avec Nemotron.', 'first-line':'Lecture déterministe, sans LLM.', 'codex':'Analyse cloud en lecture seule, sur confirmation.', 'coding':'Code candidat séparé et tests indépendants.'}
        self.mode_hint.set(hints[mode])
        self.main.rowconfigure(1,minsize=500 if mode=='coding' else 360)
        for key in ('tests','includes'):
            row=self.file_rows[key]
            if mode=='coding': row.pack(fill='x',pady=(4,0),before=self.context_actions)
            else: row.pack_forget()
        if mode in ('codex','coding'): self.estimate_box.pack(fill='x',pady=(5,0),before=self.context_actions)
        else: self.estimate_box.pack_forget()
        self.submit_button.config(text='Créer le plan  →' if mode=='plan' else 'Exécuter la mission  →')

    def root(self): return Path(self.projects[self.project.get()])
    def project_changed(self,event=None):
        self.root_label.config(text=str(self.root()))
        for var in getattr(self,'file_vars',{}).values(): var.set('')
    def render(self,text):
        self.output.config(state='normal'); self.output.delete('1.0','end')
        for line in text.splitlines(keepends=True):
            tag='title' if line.startswith('AIEOS est prêt') else 'heading' if line.startswith('#') else 'meta' if re.match(r'^(mission_id|plan_id|job_id|status|project|engine|cloud_execution_attempted|originals_unchanged):',line) else ''
            self.output.insert('end',line,tag)
        self.output.config(state='disabled')
    def copy_output(self):
        self.window.clipboard_clear(); self.window.clipboard_append(self.output.get('1.0','end-1c'))
    def guard(self):
        if self.busy: self.msg.showwarning('Mission active','Attendre la fin de la mission en cours.'); return False
        return True
    def add_project(self):
        if not self.guard(): return
        directory=self.fd.askdirectory()
        if not directory:return
        name=self.ask.askstring('Projet','Nom du projet',initialvalue=Path(directory).name)
        if not name:return
        try:
            self.projects=register_project(name,directory); self.combo.config(values=list(self.projects)); self.project.set(name.strip()); self.project_changed()
        except (ValueError,OSError) as e:self.msg.showerror('Projet',str(e))
    def pick(self,key):
        if not self.guard(): return
        paths=self.fd.askopenfilenames(initialdir=self.root())
        if not paths:return
        try:
            names=[Path(p).resolve().relative_to(self.root().resolve()).as_posix() for p in paths]; context_preview(self.root(),names); self.file_vars[key].set('; '.join(names))
        except (OSError,ValueError) as e:self.msg.showerror('Fichiers',str(e))
    def names(self,key):return split_names(self.file_vars[key].get())
    def preview(self):
        if not self.guard():return
        try:
            keys=('files','tests','includes') if self.mode.get()=='coding' else ('files',)
            rows=context_preview(self.root(),sum([self.names(k) for k in keys],[]))
            self.render(json.dumps({'project':self.project.get(),'files':rows,'total_bytes':sum(x['bytes'] for x in rows),'note':'Sélection explicite. Aucun contenu envoyé; ne pas sélectionner de secrets.'},ensure_ascii=False,indent=2))
        except (OSError,ValueError) as e:self.msg.showerror('Contexte',str(e))
    def capabilities(self):
        if self.guard():self.render(json.dumps(capability_inventory(self.root()),ensure_ascii=False,indent=2))
    def submit(self):
        if not self.guard():return
        try:
            mode=self.mode.get(); cloud=mode in ('codex','coding'); prompt=self.prompt.get('1.0','end-1c')
            cmd=mission_command(mode,self.project.get(),self.root(),prompt,self.names('files'),self.names('tests') if mode=='coding' else [],self.names('includes') if mode=='coding' else [],self.estimate.get(),approved=cloud)
            if cloud and not self.msg.askyesno('Autorisation Codex',f'Une exécution Codex dans {self.root()}\nEstimation: {self.estimate.get()} % par fenêtre (pas un plafond garanti).\nNe soumettre que des données autorisées. Mode développement: candidat séparé, pas d’intégration automatique.\nConfirmer ?'):return
            self.start(cmd)
        except (OSError,ValueError) as e:self.msg.showerror('Mission',str(e))
    def run_plan(self):
        if not self.guard():return
        try:self.start(plan_command(self.plan.get().strip(),self.synthesis.get().strip(),self.retry.get().strip()))
        except ValueError as e:self.msg.showerror('Plan',str(e))
    def open_receipt(self):
        if not self.guard():return
        ident=self.ask.askstring('Rapport','Identifiant de mission') or ''
        if re.fullmatch('[0-9a-f]{32}',ident):self.start(argv('aieos_mission.py','show',ident))
    def open_plan(self):
        if not self.guard():return
        ident=self.plan.get().strip()
        if re.fullmatch('[0-9a-f]{32}',ident):self.start(argv('aieos_planner.py','show',ident))
        else:self.msg.showerror('Plan','Identifiant invalide')
    def history(self):
        if not self.guard():return
        rows=[]
        for kind,paths in [('plan',(ROOT/'mission_plans').glob('*.json')),('coding',(ROOT/'coding_jobs').glob('*/receipt.json'))]:
            for path in paths:
                try:
                    obj=json.loads(path.read_text(encoding='utf-8'))
                    rows.append({k:obj.get(k) for k in ('project','status','created_utc','plan_id' if kind=='plan' else 'job_id')})
                except (OSError,ValueError,AttributeError):continue
        self.render(json.dumps(sorted(rows,key=lambda x:str(x.get('created_utc')),reverse=True)[:30],ensure_ascii=False,indent=2))
    def start(self,cmd):
        if not self.guard():return
        self.busy=True;self.combo.config(state='disabled');self.submit_button.config(state='disabled');self.header_status.config(text='●  En cours',bg='#443821',fg='#f4d38d');self.status.set('Mission en cours…');self.render('Exécution en cours. Aucun appel supplémentaire automatique.'); self.last=None;self.raw=''
        def worker():
            try:
                p=subprocess.run(cmd,cwd=ROOT,stdin=subprocess.DEVNULL,capture_output=True,text=True,encoding='utf-8',errors='replace',env={**os.environ,'PYTHONIOENCODING':'utf-8'},shell=False)
                self.events.put((p.returncode,p.stdout,p.stderr))
            except Exception as e:self.events.put((-1,'',str(e)))
        threading.Thread(target=worker,daemon=False).start()
    def poll(self):
        try:
            code,out,err=self.events.get_nowait();self.busy=False;self.combo.config(state='readonly');self.raw=out+ ('\nSTDERR:\n'+err if err else '');self.last=parse_output(out)
            if isinstance(self.last,dict) and self.last.get('plan_id'):self.plan.set(self.last['plan_id'])
            state=self.last.get('status') if isinstance(self.last,dict) else None
            self.submit_button.config(state='normal'); self.header_status.config(text='●  Prêt',bg='#20362f',fg='#a7e8ce'); self.status.set(f'Fin — {state or "code retour "+str(code)}')
            self.render((summarize(self.last) or self.raw or '(aucune sortie)') + ('\n\nConsulter Rapport brut pour les détails.' if self.last is not None else ''))
        except queue.Empty:pass
        self.window.after(100,self.poll)
    def show_raw(self):
        if self.guard():self.render(self.raw or 'Aucun rapport de cette session.')
    def show_diff(self):
        if not self.guard():return
        ident=self.last.get('job_id','') if isinstance(self.last,dict) else ''
        if not re.fullmatch('[0-9a-f]{32}',ident):ident=self.ask.askstring('Diff','Identifiant du job de développement') or ''
        if not re.fullmatch('[0-9a-f]{32}',ident):return
        try:self.render((ROOT/'coding_jobs'/ident/'changes.diff').read_text(encoding='utf-8'))
        except OSError as e:self.msg.showerror('Diff',str(e))
    def close(self):
        if self.busy:self.msg.showwarning('Mission active','Ne pas fermer pendant une exécution. Aucune relance automatique.');return
        self.window.destroy()


class Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name).resolve()
        for n in ('README.md','main.py','test_main.py','support.py','secret.txt'):(self.root/n).write_text('hello')
    def test_registry(self):
        path=self.root/'registry.json'; other=self.root/'other';other.mkdir()
        data=register_project('P',other,path,self.root);self.assertEqual(data['P'],str(other));self.assertEqual(load_projects(path,self.root),data)
        with self.assertRaises(ValueError):register_project('P',self.root,path,self.root)
    def test_context(self):
        self.assertEqual(context_preview(self.root,['README.md'])[0]['bytes'],5)
        for name in ('../README.md','secret.txt',str(self.root/'main.py')):
            with self.assertRaises(ValueError):context_preview(self.root,[name])
    def test_no_cloud_auto(self):
        for mode in ('auto','plan','first-line'):
            c=mission_command(mode,'P',self.root,'test',['README.md'],base=self.root);self.assertNotIn('--approve-codex',c);self.assertNotIn('--estimate',c)
    def test_cloud_approval(self):
        with self.assertRaises(ValueError):mission_command('codex','P',self.root,'test',['README.md'],estimate='5')
        c=mission_command('codex','P',self.root,'test',['README.md'],estimate='5',approved=True);self.assertIn('--approve-codex',c)
    def test_invalid_estimate(self):
        for val in ('nan','inf','0','-1','95'):
            with self.assertRaises(ValueError):estimate_value(val)
    def test_coding(self):
        c=mission_command('coding','P',self.root,'fix',['main.py'],['test_main.py'],['support.py'],'5',True)
        self.assertIn('--edit',c);self.assertIn('--test',c);self.assertIn('--include',c);self.assertIn('--approve-codex',c)
        with self.assertRaises(ValueError):mission_command('coding','P',self.root,'fix',['main.py'],estimate='5',approved=True)
    def test_plan(self):
        c=plan_command('a'*32,'T3','T1');self.assertIn('--synthesize',c);self.assertNotIn('--approve-codex',c)
        with self.assertRaises(ValueError):plan_command('../secret')
    def test_inventory_no_secret(self):
        cfg=self.root/'.codex';cfg.mkdir();(cfg/'config.toml').write_text('[mcp_servers.sample]\nenabled=false\napi_key="DO_NOT_PRINT"\n')
        agents=cfg/'agents';agents.mkdir();(agents/'reviewer.toml').write_text('secret="DO_NOT_PRINT"')
        skills=self.root/'.agents'/'skills'/'review';skills.mkdir(parents=True);(skills/'SKILL.md').write_text('DO_NOT_PRINT')
        r=capability_inventory(self.root,self.root);self.assertEqual(r['mcp_configured'],[{'name':'sample','enabled':False}]);self.assertIn('reviewer',str(r));self.assertNotIn('DO_NOT_PRINT',str(r))
    def test_parse(self):
        d=parse_output('{"status":"review_results","tasks":[]}\nplan: path');self.assertEqual(d['status'],'review_results');self.assertIn('review_results',summarize(d))
    def test_prompt_is_one_argument(self):
        prompt='test & echo "hello"'; c=mission_command('auto','P',self.root,prompt,['README.md']);self.assertEqual(c[c.index('--prompt')+1],prompt)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',nargs='?',choices=['self-test','gui'],default='gui');args=p.parse_args()
    if args.command=='self-test':return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful() else 1
    import tkinter as tk
    window=tk.Tk()
    try:Dashboard(window)
    except (ValueError,OSError) as e:
        from tkinter import messagebox
        messagebox.showerror('AIEOS',str(e));window.destroy();return 1
    window.mainloop();return 0

if __name__=='__main__':raise SystemExit(main())
