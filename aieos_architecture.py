"""Compact, source-backed facts for functional explanations of Python modules."""
import ast
import json
import re


def call_name(node):
    if isinstance(node,ast.Name):
        return node.id
    if isinstance(node,ast.Attribute) and isinstance(node.value,ast.Name):
        return f'{node.value.id}.{node.attr}'
    return ''


def body_nodes(owner):
    pending = list(reversed(owner.body))
    while pending:
        node = pending.pop()
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)):
            continue
        yield node
        pending.extend(reversed(list(ast.iter_child_nodes(node))))


def architecture_facts(sources, terms):
    from aieos_search import matching_lines
    required, optional, uncovered, functional = [], [], [], set()
    for path,text,_ in sources:
        if not path.endswith('.py'):
            continue
        try:
            tree = ast.parse(text)
        except (SyntaxError,ValueError,RecursionError):
            uncovered.append(path)
            continue
        lines = text.splitlines()
        scores = {line+1:score for score,line in matching_lines(lines,terms)}
        specific = []
        choices = []

        def fact(node,message):
            return f'{message} (`{path}:{node.lineno}`)'

        for owner in ast.walk(tree):
            if (not isinstance(owner,(ast.FunctionDef,ast.AsyncFunctionDef))
                    or owner.name == 'main' or owner.name.startswith('test_')):
                continue
            nodes = list(body_nodes(owner))
            calls = [(call_name(n.func),n) for n in nodes if isinstance(n,ast.Call)]
            for name,call in calls:
                keywords = {k.arg:k.value for k in call.keywords}
                if name == 'build_graph' and isinstance(keywords.get('local_runner'),ast.Name):
                    specific.append(fact(call,f'`{owner.name}()` construit le graphe avec `build_graph()` et lui confie le traitement local `{keywords["local_runner"].id}`.'))
                    classifier = keywords.get('classifier')
                    if isinstance(classifier,ast.Lambda) and isinstance(classifier.body,ast.Tuple):
                        route = classifier.body.elts[0] if classifier.body.elts else None
                        if isinstance(route,ast.Constant) and route.value == 'local':
                            specific.append(fact(call,'Pour ce parcours, l’orchestrateur fournit un classifieur qui impose la route `local`.'))
                elif owner.name == 'request_for' and name == 'recommend':
                    specific.append(fact(call,'`request_for()` confie le choix du moteur à `recommend()` lors de la préparation de la demande.'))
                elif name == 'graph.invoke' and any(isinstance(n,ast.Dict) and
                        any(isinstance(k,ast.Constant) and k.value=='local_requested' and
                            isinstance(v,ast.Constant) and v.value is True for k,v in zip(n.keys,n.values))
                        for n in call.args):
                    specific.append(fact(call,'L’orchestrateur invoque le graphe avec `local_requested=True` et récupère son état de sortie.'))
                elif name == 'SqliteSaver.from_conn_string':
                    specific.append(fact(call,'Le parcours ouvre un `SqliteSaver` pour conserver les checkpoints du graphe.'))
                elif owner.name == 'build_graph' and name == 'g.add_edge' and len(call.args)==2:
                    start,end = call.args
                    if isinstance(start,ast.Name) and start.id=='START' and isinstance(end,ast.Constant):
                        specific.append(fact(call,f'Le graphe commence par le nœud `{end.value}`.'))
                elif owner.name == 'build_graph' and name == 'g.add_conditional_edges' and call.args:
                    if isinstance(call.args[0],ast.Constant) and call.args[0].value=='classify' and len(call.args)>2:
                        mapping = call.args[2]
                        if isinstance(mapping,ast.Dict) and {n.value for n in mapping.keys
                                if isinstance(n,ast.Constant)}=={'quota','other'}:
                            specific.append(fact(call,'Après la classification, le câblage du graphe dirige l’exécution vers `quota` ou `other` selon la route.'))
                elif owner.name == 'other_node' and name == 'local_update' and len(call.args)==2 and isinstance(call.args[1],ast.Name):
                    guard = next((node.test for node in nodes if isinstance(node,ast.If)
                                  and any(child is call for stmt in node.body for child in ast.walk(stmt))), None)
                    if guard is not None and ast.unparse(guard) == "state['route'] == 'local' and state.get('local_requested')":
                        specific.append(fact(call,'Le nœud `other` appelle `local_update()` avec le traitement injecté si la route est `local` et que l’état demande son exécution.'))
                    else:
                        specific.append(fact(call,f'La branche `{owner.name}()` transmet le traitement `{call.args[1].id}` à `local_update()`.'))
                elif owner.name == 'local_update' and name == 'runner':
                    specific.append(fact(call,'`local_update()` exécute le traitement fourni avec l’état courant.'))
                elif name == 'g.compile' and isinstance(keywords.get('checkpointer'),ast.Name):
                    specific.append(fact(call,'Le graphe est compilé avec le mécanisme de checkpoint fourni.'))
                elif name == 'state.get' and owner.name == 'local' and any(isinstance(arg,ast.Constant)
                        and arg.value=='local_result' for arg in call.args):
                    specific.append(fact(call,'L’orchestrateur récupère `local_result` dans l’état retourné par le graphe.'))
                elif (owner.name == 'find' and name == 'db.execute' and any(isinstance(n,ast.Constant)
                      and isinstance(n.value,str) and 'project_memory_fts MATCH' in n.value and 'm.scope=' in n.value
                      for arg in call.args for n in ast.walk(arg))):
                    specific.append(fact(call,'`find()` recherche les souvenirs dans l’index FTS et les filtre par périmètre de projet.'))
                elif owner.name == 'run' and name == 'test_run' and any(isinstance(arg,ast.Name) and arg.id=='stage' for arg in call.args):
                    target = next((ast.unparse(node.targets[0]) for node in nodes if isinstance(node,ast.Assign)
                                   and node.value is call), None)
                    stage = {'baseline':'pour établir le résultat initial', "report['tests_after']":'après la génération du candidat'}.get(target)
                    if stage:
                        specific.append(fact(call,f'`run()` lance les tests indépendants sur la copie de travail {stage}.'))
            if owner.name == 'local_update':
                for node in nodes:
                    if isinstance(node,ast.Dict) and any(isinstance(k,ast.Constant) and k.value=='local_result'
                            and isinstance(v,ast.Name) and v.id=='result' for k,v in zip(node.keys,node.values)):
                        specific.append(fact(node,'Le résultat du traitement local est réinscrit dans l’état sous `local_result`.'))
            ranked = [(scores.get(call.lineno,0),name,call) for name,call in calls if name]
            if ranked:
                score,name,call = max(ranked,key=lambda p:(p[0],-p[2].lineno))
                choices.append((2*scores.get(owner.lineno,0)+score,call.lineno,
                                fact(call,f'`{owner.name}()` appelle `{name}()`.')))
            else:
                choices.append((scores.get(owner.lineno,0),owner.lineno,
                                fact(owner,f'Le module déclare `{owner.name}()`.')))
        ranked_choices = [p[2] for p in sorted(choices,key=lambda p:(-p[0],p[1]))[:3]]
        if specific:
            required.extend(dict.fromkeys(specific))
            functional.add(path)
            # Generic helper calls add little to an already proven module role.
            optional.extend(p[2] for p in sorted(choices,key=lambda p:(-p[0],p[1]))[:1] if p[0] >= 5)
        elif ranked_choices:
            required.append(ranked_choices[0])
            optional.extend(ranked_choices[1:])
        else:
            uncovered.append(path)
    return required, optional, uncovered, functional


def select_facts(answer, count):
    fence = re.fullmatch(r'\s*```(?:json)?\s*\n(.*?)\n\s*```\s*',answer,re.DOTALL|re.IGNORECASE)
    if fence:
        answer = fence.group(1)
    decoded = json.loads(answer)
    if (not isinstance(decoded,dict) or set(decoded)!={'details'} or not isinstance(decoded['details'],list)
            or len(decoded['details'])>4 or any(type(i) is not int or not 1<=i<=count for i in decoded['details'])):
        raise ValueError('Sélection de preuves Ollama invalide.')
    return list(dict.fromkeys(decoded['details']))
