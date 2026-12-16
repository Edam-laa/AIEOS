# Checkpoint technique AIEOS

## Finalisation de l’interface et de l’intégration Codex

Base `9c33ff49cd7fb2e469178d82c044fbee0f2a532c`. L’interface existante conserve le flux de réponse, le journal, LangGraph et SQLite. Elle permet de copier le Markdown d’une réponse ou un bloc de code, de coller du texte ou une image PNG/JPEG, de joindre des fichiers par sélection ou glisser-déposer, et de prévisualiser ou télécharger les pièces. Les formats documentaires pris en charge réutilisent l’extraction locale existante. Certains PDF dépourvus de couche texte restent téléchargeables. Les aperçus de texte et le HTML des réponses sont affichés sous forme de texte ou de nœuds DOM avec liens HTTP(S) contrôlés.

- L’édition d’un prompt ajoute un tour et conserve l’original. La régénération rejoue les demandes admissibles en lecture seule, avec contrôle d’empreinte des sources. Pour Codex, elle crée une demande soumise à une nouvelle autorisation et au contrôle du quota. Les tours d’édition de code, de délégation de plan et de reprise native sont exclus. La recherche retrouve les titres et les prompts. La suppression confirmée retire la conversation de SQLite et conserve les rapports, les checkpoints et les sessions natives indépendants.
- Le flux respecte la position de lecture et l’activité réelle est consultable dans chaque tour. L’arrêt annule une demande en file, ferme une connexion de génération Ollama ou envoie `turn/interrupt` avec les identifiants du tour et de la session App Server. Le statut Codex attend `turn/completed` avec l’état `interrupted`. Les étapes Python, les précontrôles et le développement via `codex exec` restent sans commande d’arrêt pendant leur exécution. [Codex App Server](https://learn.chatgpt.com/docs/app-server)
- Les capacités texte, vision, outils et raisonnement suivent les métadonnées du moteur. Une pièce image filtre les modèles sur la vision déclarée. `Auto` et les sélections manuelles restent disponibles. OpenCode reste dans le banc d’essai. Aucune nouvelle dépendance ni nouveau modèle.
- Sur Windows, le détecteur partagé privilégie le binaire de l’installation npm `@openai/codex` lorsque les versions du lanceur, du paquet natif et du binaire correspondent. Il contrôle le format exécutable, écarte les copies du dépôt et les dossiers résiduels `.codex-*`, puis peut utiliser un binaire natif présent dans le PATH. Ces vérifications portent sur l’installation et la version. La compatibilité sans environnement, la connexion ChatGPT, les contrôles de quota et le sandbox continuent de conditionner les missions. La préférence d’ouverture native se règle dans le dialogue d’autorisation et utilise l’identifiant UUID de la session observée. [Résolution du binaire dans le SDK Codex](https://github.com/openai/codex/blob/main/sdk/typescript/src/exec.ts)

### Contexte du tour Codex observé

Le tour réel signalé par l’utilisateur avec `gpt-6-sol` et l’effort `medium` est retrouvé dans la base locale. L’aperçu de **165 tokens estimés** concernait les 320 caractères du prompt. Le transport App Server a également reçu deux sources dont les copies conservées totalisent **5 836 octets**, soit **2 919 tokens estimés** par l’heuristique AIEOS. Le périmètre comportait un fichier d’instructions globales. La demande n’avait aucune pièce jointe et démarrait une nouvelle session. Les compteurs Codex conservés indiquent **18 376 tokens d’entrée**, dont **0 en cache**, et **549 en sortie** pour un tour cloud et zéro appel Ollama.

App Server fournit le total observé et les tokens en cache. La part exacte des sources, des instructions et du contexte ajouté par Codex reste inconnue. Le journal distingue désormais les estimations du prompt, du message préparé, des sources et des pièces texte, ainsi que le nombre d’images et de fichiers d’instructions et l’éventuelle reprise de session. La sérialisation des sources et des pièces est plus compacte, et le chemin CLI consulte le manifeste déjà présent dans sa copie. Les instantanés de quota à 38 % et 39 % sont des relevés de fenêtre. Ils ne mesurent pas la consommation de ce tour.

| Validation | Résultat observé |
| --- | --- |
| Suite hors ligne | 172 tests réussis, dont les 167 historiques. Les scénarios ajoutés couvrent l’édition, la recherche et la suppression, la régénération avec contrôle des sources et consentement, le refus de rejouer une édition, la fermeture du flux Ollama sur HTTP local et la correspondance des paquets npm. Le test App Server vérifie aussi la commande d’arrêt et son état terminal. |
| Navigateur intégré | Sur une instance temporaire et des fournisseurs simulés, vérification d’un fragment avant réponse finale, du maintien du défilement dans l’historique, du Markdown, de la copie, du collage texte et PNG, du filtre vision, de l’aperçu et du retrait de l’image, de l’édition et de la régénération, de la gestion des conversations, de l’activité, du lien natif et de l’arrêt App Server. |
| Codex installé | Le binaire npm `0.166.0` a été résolu sans changement de PATH et a passé `login status` (ChatGPT) et `supports_no_environment`. L’ouverture du lien et l’arrêt Codex ont été vérifiés avec les événements simulés. Aucun nouveau tour cloud. |

## Évaluation Build vs Reuse

Base 438f34bf5742ab817e56c0834a29d9c94df2966a. Le [rapport Build vs Reuse](BUILD_VS_REUSE.md) consigne les versions, licences, mesures et décisions. OpenCode 2.5.1 a été testé à part avec Nemotron dans MXC et un relais Ollama local. Son édition sur copie a passé deux tests indépendants, mais les huit commandes du premier passage ont dépassé leur délai de sortie. Il reste à l’étape du banc d’essai. AIEOS a validé six cas sur huit sur le dépôt de contrôle.

Semantic Router, Aider et RouteLLM ne sont pas des dépendances produit. Les expérimentations réutilisent leurs méthodes sur un corpus bilingue et un dépôt fictif. Le comparateur apparié prépare les mesures AIEOS/Codex sans lancer d’inférence cloud. La suite de non-régression compte 167 tests réussis.

## Correction du routage conversationnel

Base `fa579259138953ec04f8134c01e61b72b32113a3`. Le correctif local `AIEOS_conversation_fix.patch` traitait quelques formulations exactes, tandis que l’aperçu web lançait encore la recherche de fichiers. L’intention est maintenant évaluée avant la sélection. L’aperçu travaille sur le message et les fichiers déjà sélectionnés. La recherche dans le dépôt commence à l’envoi si la demande en a besoin.

- Les salutations et les questions sur les capacités utilisent une réponse directe. Les questions générales utilisent normalement un seul appel Ollama, avec un extrait récent de la conversation et aucun fichier du projet. Une suite ambiguë à une mission de projet peut utiliser une décision Ollama supplémentaire bornée à 32 tokens de sortie. Ce contrôle reçoit le message, un extrait de la demande précédente et les noms de sources. Une décision incertaine reste en conversation.
- Les recherches de fonctions Python donnent les noms et lignes observés dans l’arbre syntaxique. Une demande de correction sur copie exige une cible et des tests. Si l’utilisateur évoque une architecture complexe sans préciser laquelle, AIEOS demande le périmètre. Une analyse de projet complexe peut préparer Codex, avec le budget, le périmètre et les résultats pertinents présentés avant l’autorisation. Les sources déjà sélectionnées restent soumises au contrôle d’empreinte.

| Validation | Résultat observé |
| --- | --- |
| Suite de non-régression | 167 tests hors ligne. Couverture du routage général, de l’aperçu sans lecture ni inférence, des fonctions du projet, de la correction sur copie et de l’autorisation Codex simulée. |
| Deux formulations sur les capacités | Réponse directe, aucun fichier sélectionné, zéro appel modèle. |
| Nemotron 3 Nano local | Définition du machine learning, distinction RAG et fine-tuning, puis application de cette distinction à des sujets de cours. Un appel par tour, aucun fichier du projet et respectivement 6, 7 et 6 fragments publics émis. |
| Navigateur intégré | Réponse d’accueil immédiate et début de la réponse Ollama affiché avant la fin du tour. Les deux réponses sont revenues après rechargement. |
| Recherche de fonctions sur le dépôt réel | Python a retrouvé des déclarations de routage avec leurs lignes, sans appel modèle. |

Les limites de l’inférence de contexte restent explicites. Un message de projet sans cible identifiable peut demander une précision, et la recherche déterministe de fonctions couvre les sources Python. La validation n’a déclenché aucune inférence cloud.

## Stabilisation du 16 décembre 2026

Stabilisation du 16 décembre 2026 à partir de `3fb26cf1f7b845bdd6f38b995db75caf9a68e57a`, branche `review/conversational-mvp`.

## Stabilisation des agents

- **Contexte et routage.** La sélection automatique combine la liste Git des fichiers suivis ou non ignorés, une vérification des exclusions pour les fichiers suivis eux-mêmes, le filtre de confidentialité et le classement des chemins, déclarations et imports. Les anciens `codex_probe_*.json` et `codex_run_*.json` sont exclus. Les inventaires structurels, recherches littérales, comparaisons et commandes Git de lecture dédiées s’exécutent avec Python. Un audit qualitatif peut ajouter une synthèse Ollama ou proposer Codex directement lorsque le contexte est trop large, avec estimation et consentement. Une interdiction explicite empêche la préparation d’un appel cloud et la délégation du plan.
- **Exécution locale.** Nemotron et Qwen restent dans le catalogue existant. Ollama peut proposer un seul remplacement littéral dans un petit fichier Python si l’utilisateur demande une copie protégée et fournit des tests. Python valide le remplacement et la syntaxe. Le Coding Executor exécute les tests indépendants sous le profil Windows restreint, compare les originaux et conserve le diff et le reçu. Si le profil restreint échoue, le candidat local reste bloqué. Les commandes générales et les modifications automatiques des originaux restent hors de ce parcours.
- **Conversation.** Ollama transmet le contenu public de son flux. App Server transmet les fragments `item/agentMessage/delta` du tour courant et le texte final des messages observés. Codex CLI est consommé en JSONL et affiche les messages à leur arrivée, notamment lorsque l’item est terminé. Le journal projette les événements de commande, de fichiers, de tests et d’agents disponibles. Le lien natif utilise l’identifiant de session reçu. L’interface rend les tableaux, titres, listes et blocs de code en construisant du DOM à partir de texte. [Codex App Server](https://learn.chatgpt.com/docs/app-server) · [Codex CLI en mode non interactif](https://learn.chatgpt.com/docs/non-interactive-mode#make-output-machine-readable) · [Ollama Chat API](https://docs.ollama.com/api/chat)
- **Reprise et mesures.** Un échec local indique la cause observable et autorise au plus un essai automatique supplémentaire avec un plafond borné. Les fragments valides, les plans et les événements restent sur disque. Une reprise locale explicite vérifie les SHA des sources et reprend les pièces initiales. L’escalade prépare un tour Codex distinct avec les résultats partiels à examiner et le périmètre affiché avant consentement. La file SQLite garde un seul tour actif par conversation et ne rejoue pas un tour cloud interrompu. Le journal distingue les appels locaux, les tours cloud, les opérations Python, les réutilisations, les échecs et les reprises. Les tokens affichés sont ceux reçus des fournisseurs. Le contrôle des sources, le diff et les tests sont consignés comme preuves de qualité.

| Vérification du 16 décembre | Résultat observé |
| --- | --- |
| Suite hors ligne | 163 tests, dont les scénarios de sélection Git, contexte d’architecture, référence inventée, reprise locale, autorisation et candidat protégé. |
| Demande d’architecture sur le dépôt réel | Python a retenu `aieos_orchestrator.py`, `aieos_graph.py`, `aieos_planner.py` et deux dépendances. Une opération déterministe, zéro appel Ollama, zéro tour cloud. |
| Ollama local réel | Une première synthèse Nemotron en streaming a terminé en un appel, avec 823 tokens en entrée et 274 en sortie, mais a cité un fichier inexistant. Le parcours final distingue désormais la vue structurelle Python et contrôle les références de la synthèse. |
| Correction réelle sur copie de démonstration | Un appel Ollama, 131 tokens en entrée et 23 en sortie. Le test après remplacement a réussi sous sandbox Windows, le diff existe et le fichier original est resté identique. Zéro tour cloud. |
| Navigateur intégré | Texte simulé affiché en cours de tour, puis titre, tableau et bloc de code visibles. La réponse est retrouvée après rechargement depuis la conversation sauvegardée. |
| Codex installé | `codex-cli 0.178.0-alpha.5`. Les notifications App Server, l’isolation des autres tours et l’absence de raisonnement dans les événements publics sont couvertes hors ligne. |

Les imports décrivent des dépendances statiques et la sélection reste bornée. La conformité des références d’une synthèse ne prouve pas chacune de ses conclusions. Le journal montre l’activité des agents uniquement quand le transport la signale. L’adaptateur App Server de lecture conserve son mode sans environnement. Le streaming Codex réel, l’activité native d’un sous-agent et l’ouverture native pendant un nouveau tour restent à vérifier lors d’une mission autorisée. Une opération cloud déjà partie et interrompue doit être examinée avant une nouvelle demande.

## Parcours opérationnels

- L’interface web permet de choisir un projet, de poursuivre une conversation, de joindre des fichiers et de suivre le journal d’exécution. La base SQLite des conversations conserve les pièces jointes, résultats, autorisations et événements. LangGraph réutilise sa base de checkpoints.
- Le routage Auto utilise Python pour les opérations déterministes prises en charge. Il tient compte de la vision, des tests disponibles et de la taille du contexte pour proposer Ollama ou Codex. Une estimation de quota et une autorisation distincte restent nécessaires avant Codex. Sans estimation, une demande complexe reste locale avec une limite signalée.
- La sélection du contexte combine les noms de fichiers explicitement mentionnés et un inventaire déterministe du dépôt. Elle classe les chemins, les déclarations de fonctions et classes, et un extrait du contenu selon les termes de la demande. Elle écarte les dossiers privés, liens et jonctions, et limite la sélection automatique à huit fichiers. Pour une modification, les tests découverts sont séparés des fichiers modifiables.
- Les plans peuvent enchaîner Python, Ollama et Codex. Les résultats déterministes et locaux sont enregistrés dans le plan. Une demande de délégation d’une tâche Codex crée un tour en attente d’autorisation avec le prompt, le fichier et les résultats transmis affichés dans la conversation. Après la réponse Codex, les étapes Python ou Ollama dépendantes reprennent et les résultats sont enregistrés. Aucun appel cloud n’a lieu lors de la planification ou avant l’autorisation du tour.
- Le prompt original, les conversations, les checkpoints LangGraph des tours locaux, les journaux, les reçus et les liens Codex natifs sont conservés. Le journal `Efficacité` et le résultat de chaque tour indiquent le nombre d’appels évités par Python, les utilisations du cache et les compteurs de tokens effectivement reçus. Les estimations de quota restent distinctes de ces compteurs.
- Les missions Codex passent par un écran d’autorisation et un contrôle de quota. Une demande bloquée reste en attente. Les identifiants de session observés alimentent le lien d’ouverture dans Codex. Le Coding Executor prépare un diff sur des copies et vérifie le candidat avec des tests indépendants.

## Preuves de validation du checkpoint du 15 décembre

| Vérification | Résultat observé |
| --- | --- |
| Tests de non-régression et d’intégration du projet | 157 tests hors ligne réussis après cette modification, contre 151 au checkpoint précédent. Les nouveaux cas couvrent le contexte implicite et les capacités, la séparation des tests, le transfert Python → Codex → Ollama, l’autorisation cloud, le refus de sources modifiées et les deux chemins de repli du sandbox. Les fournisseurs cloud des tests sont simulés. |
| Navigateur | Lecture de la première ligne d’un fichier par Python, journal affiché, réponse retrouvée après rechargement et réouverture depuis la barre latérale. Affichage vérifié à 390 px sans débordement horizontal. |
| Ollama | Réponse exacte avec Nemotron 3 Nano 4B en mode Auto. Mission locale menée à terme avec Qwen 3 4B sur une RTX 3050. Le catalogue des deux modèles indiquait une capacité texte sans vision. |
| Documents | Extraction effective du texte d’un PDF de test avec `pdftotext`. |
| Codex App Server | Configuration effective contrôlée et préparation d’une session éphémère en lecture seule. Le tour modèle, la reprise et les liens natifs ont été couverts par simulation. |
| Sandbox Windows réel, sans inférence | `unelevated` a échoué à lancer le sandbox natif dans cet environnement (`registered Core process has no package identity`), et `elevated` a signalé un service de provisionnement indisponible. MXC a confirmé la lecture de la copie, le refus de lecture hors périmètre et le refus d’écriture hors copie. Un test Python réel a ensuite réussi dans MXC sous le profil restreint (`1 test`, `OK`). |
| Code web | `node --check web/app.js` et `git diff --check` réussis. Le dialogue d’autorisation montre désormais aussi l’avertissement du Coding Executor. |

La commande complète des tests hors ligne figure dans le [README](README.md#vérifier-hors-ligne).

## Limites et sandbox Windows

- Le Coding Executor essaie le profil de lectures restreintes du backend configuré, puis MXC sous le même profil si `unelevated` échoue. MXC a réussi les contrôles natifs sur ce PC, ce qui rétablit la préparation et les tests indépendants sans élargir les lectures. Si les lectures restreintes échouent aussi, le repli `workspace-write` exige l’autorisation donnée après affichage de son périmètre plus large, puis un contrôle réel de l’écriture dans la copie et du refus hors copie. Ce repli peut lire d’autres fichiers accessibles au compte. Le réseau reste désactivé et un échec bloque l’inférence. Aucun tour Codex de développement réel n’a été lancé pour cette validation. [Documentation du sandbox Windows de Codex](https://learn.chatgpt.com/docs/windows/windows-sandbox)
- La recherche automatique classe jusqu’à 500 chemins et utilise les 12 premiers Ko pour le classement. Hors dépôt Git, le parcours de découverte descend jusqu’à quatre niveaux. Elle peut manquer une relation sans indice lexical ou statique. L’utilisateur peut choisir les fichiers manuellement. Une tâche Codex planifiée exige une estimation et une autorisation explicite dans un tour séparé.
- Les images nécessitent un modèle dont le catalogue confirme la capacité image. Sur les modèles Ollama vérifiés, cette capacité est indisponible. L’extraction PDF exige une couche de texte et un `pdftotext` fonctionnel. Les formats XLS historiques et l’OCR sont hors du MVP.
- L’estimation de quota est une estimation manuelle. Les compteurs réellement reçus apparaissent dans le journal. Les Skills, MCP et sous-agents sont inventoriés, et l’activation de capacités supplémentaires se fait dans Codex natif.

## Reprise de la revue

La branche de revue rassemble les sources, les tests, le fichier de dépendances et l’interface web. Conservez les données d’exploitation sur le PC, notamment les bases SQLite, les exports de sessions, les pièces jointes, les dossiers de missions et de développement, les configurations privées et les sauvegardes. Avant une publication ultérieure, examinez le contenu indexé et contrôlez les secrets dans l’historique destiné au partage.

Utilisez ce checkpoint pour reprendre le contexte dans Codex ou ChatGPT. Pour tout changement soumis en revue, indiquez le SHA de départ, les fichiers touchés et les tests effectivement exécutés. MXC a été vérifié pour les précontrôles et les tests hors inférence. La génération d’un correctif et la validation d’un candidat réel par Codex restent à vérifier lors d’une mission expressément autorisée.
