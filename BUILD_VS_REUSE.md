# AIEOS — Build vs Reuse

Évaluation du 16 décembre 2026 sur Windows, base 438f34bf5742ab817e56c0834a29d9c94df2966a. RTX 3050 Laptop 6 144 Mio. Les essais partagent un projet Python fictif, sans données du dépôt réel ni secrets. Les durées exploratoires proviennent d’un passage et ne constituent pas un test statistique.

## Sources et décisions

| Composant | Version et licence | Décision |
| --- | --- | --- |
| [OpenCode](https://github.com/anomalyco/opencode/releases/tag/v2.5.1) | 2.5.1 stable, MIT. Tag résolu en d98c6c183c72d0f9aa66108721b2a27c04936df2. Dépôt non archivé, activité vérifiée le 16 décembre 2026. | Binaire portable et CLI structurée validés au stade expérimental. Activation produit écartée à ce stade en raison du blocage à la fermeture, de la consommation observée et de la qualité des lectures. |
| [Semantic Router](https://github.com/aurelio-labs/semantic-router/tree/v1.4.0) | 1.4.0 stable, MIT, publiée le 8 décembre 2026. Dépôt non archivé. | Pas de dépendance produit. Les deux modèles locaux déjà installés ont renvoyé HTTP 501 à l’API d’embeddings. Le témoin sans modèle ne justifie pas de remplacer le routeur actuel. |
| [Aider Repo Map](https://github.com/Aider-AI/aider/blob/v0.86.0/aider/repomap.py) | 0.86.0, Apache-2.0. Dernière release repérée le 9 août 2025, activité du dépôt le 22 mai 2026. | Le classement par dépendances mérite un essai plus large. Aucun paquet repris pour le moment. |
| [RouteLLM](https://github.com/lm-sys/RouteLLM/tree/0b64fdafe049e596a3f5657c219329f24af24198) | Révision 0b64fdafe049e596a3f5657c219329f24af24198, Apache-2.0. Pas de release GitHub stable repérée, activité du dépôt datée du 10 août 2024. | Reprise du protocole apparié qualité/coût. Les poids et dépendances du routeur préentraîné restent hors d’AIEOS. |

## OpenCode sur Ollama

Le téléchargement est le ZIP Windows x64 officiel de la release 2.5.1. SHA-256 de l’archive **0072544b2a8bc9c8abbd866c7989bf41e70e8ff003b077acec8edbe63e7fe430**. Le banc vérifie aussi le SHA-256 du binaire extrait. La copie portable reste sous le dossier ignoré coding_jobs. L’installation npm 1.14.21 reste en place.

Les répertoires XDG du candidat, ses configurations et sa base de sessions sont temporaires. Le profil MXC vérifie une lecture interne et le refus d’une lecture hors espace. Le proxy Windows autorise la boucle locale requise par le serveur privé et rejette la destination de contrôle hors liste avec HTTP 403. Le fournisseur de test n’a qu’un endpoint, un relais HTTP local qui refuse toute route autre que /v1/chat/completions et tout modèle autre que le modèle Ollama choisi. Le test ne transmet aucune clé, refuse les fournisseurs supplémentaires et bloque les intégrations, MCP, skills, plugins externes et shell. Les tests de code passent par le lanceur indépendant MXC avec réseau désactivé. [API officielle OpenCode](https://opencode.ai/docs/build/api) · [CLI structurée](https://opencode.ai/docs/cli/commands/) · [Politiques OpenCode](https://opencode.ai/docs/policies/) · [Sandbox Windows MXC](https://learn.chatgpt.com/docs/windows/windows-sandbox)

Le test compare huit tours, dont les deux tours du scénario de reprise, avec Nemotron 3 Nano 4B. Le premier parcours OpenCode a été plafonné à 40 secondes par commande. Le passage de contrôle AIEOS utilise un véritable dépôt Git indépendant, car le premier essai AIEOS héritait à tort de l’exclusion du dossier de test parent. OpenCode avait bien accès à ses fichiers fictifs dans le premier essai, comme l’attestent les événements de lecture et d’édition. Les durées mesurent le processus ou le tour complet. Les prises de mesure GPU donnent le total de la carte, celles de RAM les working sets observés des processus correspondants. Les tokens proviennent du fournisseur ou du relais, y compris les requêtes auxiliaires observées.

| Cas | AIEOS, résultat et durée | OpenCode initial, résultat observable | Appels AIEOS / OpenCode |
| --- | --- | --- | --- |
| Conversation | Réponse exacte, 3,41 s | Réponse exacte, délai dépassé | 1 / 2 |
| Exploration | Périmètre non résolu, 1,73 s | Lecture réelle, réponse publique inutilisable | 1 / 4 |
| Recherche | Fonction et ligne exactes, 0,43 s | Aucune réponse exploitable | 0 / 2 |
| Lecture | Première ligne exacte, 0,24 s | L’outil a lu la bonne ligne, le modèle l’a mal retranscrite | 0 / 8 |
| Dépendances | Import et symboles trouvés, 0,33 s | Tâche non résolue | 0 / 5 |
| Correction sur copie | Remplacement rejeté, original intact, 2,75 s | Modification effective, 2 tests indépendants réussis, délai dépassé | 1 / 5 |
| Mémorisation | Réponse correcte, 0,45 s | Réponse correcte et identifiant de session, délai dépassé | 1 / 2 |
| Reprise | Code rappelé exactement, 0,71 s | Code rappelé avec le même identifiant natif, délai dépassé | 1 / 1 |

AIEOS valide **6 tours sur 8** de bout en bout. OpenCode satisfait le critère de contenu ou de modification sur **4 tours sur 8**, mais **8 sur 8** dépassent le délai de fermeture du processus sous MXC. Les vrais événements observés incluent step_start, text, tool_use et step_finish. Le poids de cette limite est pratique : pendant ce premier passage, 16 processus du binaire portable sont restés actifs et ont dû être arrêtés par chemin exact. Le banc isole désormais un binaire par passage et termine les enfants du processus de test, puis les serveurs résiduels issus de ce seul binaire.

Sur les huit cas, AIEOS a effectué 5 appels locaux et observé **849 tokens en entrée, 97 en sortie**. OpenCode a envoyé **29 requêtes locales**. Les 25 dont les compteurs sont arrivés totalisent **41 274 tokens en entrée, 3 693 en sortie**. Ces nombres sont un plancher observé. Des requêtes en cours au moment du délai n’ont pas de compteurs finaux. Les trois cas Python d’AIEOS ont demandé zéro appel modèle. La somme des durées AIEOS était d’environ 10 s. Les durées OpenCode plafonnées ne donnent pas une latence d’inférence moyenne.

Le pic VRAM de la carte atteint 3 036 Mio côté AIEOS et 3 215 Mio côté OpenCode, avec des pointes d’utilisation GPU à 100 %. Ollama rapporte 2 820 197 579 octets sur le GPU pour un modèle de la même taille totale, ce qui confirme le placement du modèle sur la RTX. Le working set Python AIEOS atteint 74,3 Mio et le working set des processus Ollama environ 98 Mio. Le premier tour OpenCode atteint 333,6 Mio. Le pic global de 2 759 Mio à la fin inclut les processus résiduels et ne mesure pas la RAM d’une instance seule.

Le contrôle ciblé a répété la conversation et la correction dans un dépôt Git isolé, avec un délai de 24 secondes avant nettoyage. La conversation a renvoyé la bonne réponse en 24,03 s mais la commande a encore dépassé le délai. La correction a échoué sur une différence d’espacement dans le texte à remplacer. Les deux tests indépendants ont échoué sur le candidat inchangé. Le working set OpenCode plafonne à 336,3 Mio sur ce contrôle nettoyé. Aucun processus du dossier d’essai ne restait après le contrôle et l’installation npm affichait toujours 1.14.21.

**Décision.** Le correctif et la reprise natifs sont intéressants, mais le parcours CLI n’atteint pas le niveau de fiabilité requis pour un moteur sélectionnable. AIEOS conserve son moteur actuel et son flux Codex natif. Le prochain test utile est celui du serveur OpenCode maintenu le temps d’une session, avec un signal indépendant de fin et un contrôle explicite du cycle de vie.

## Routage et contexte

Sur 34 formulations distinctes des exemples de référence, en français et anglais, le routeur AIEOS classe 34 demandes correctement et ne déclenche aucune exploration sur les demandes générales. Le témoin par trigrammes classe 27 demandes correctement et enverrait quatre demandes générales vers le projet. Les médianes CPU mesurées par demande sont de 62,5 µs et 477,6 µs. Ce test est un témoin lexical de l’approche à exemples, pas une mesure du paquet Semantic Router ni d’un modèle d’embeddings multilingue. Les deux échecs HTTP 501 sont des contrôles de compatibilité avec les modèles installés, pas une conclusion sur les performances d’un encodeur distinct. [Encodeurs Semantic Router](https://docs.aurelio.ai/semantic-router/user-guide/components/encoders) · [API d’embeddings Ollama](https://docs.ollama.com/api/embed)

Sur six requêtes synthétiques, la recherche actuelle atteint un rappel moyen à 3 de 0,75. Le témoin AST avec propagation sur les imports atteint 1,00. La précision à trois places fixes passe de 0,33 à 0,44. L’index témoin coûte 245 ms à construire sur ce petit projet, puis le classement prend moins de 1 ms par requête. La recherche actuelle rescanne l’inventaire et parcourt les sources à chaque appel. Les deux variantes écartent le fichier exclu par Git. Le gain est un signal pour évaluer le graphe sur des dépôts plus variés. Le témoin ne mesure ni les grammaires Tree-sitter, ni le budget de signatures, ni les caches natifs de Repo Map. L’import direct de Repo Map tirerait des dépendances supplémentaires telles que NetworkX, Tree-sitter et les utilitaires d’Aider. [Documentation Repo Map](https://aider.chat/docs/repomap.html)

## Comparaison AIEOS et Codex seul prête à lancer

Le manifeste généré par benchmarks/pair_score.py fournit les mêmes fixtures, consignes, états de session et critères aux deux branches du test. La méthode reprend la séparation entre qualité et proportion de requêtes envoyées au modèle fort. Les modèles de RouteLLM et leurs seuils publiés n’ont pas été calibrés pour Nemotron, Qwen ou Codex. [Protocole d’évaluation RouteLLM](https://github.com/lm-sys/RouteLLM/tree/main/routellm/evals)

Pour l’exécution future, préparer deux copies identiques et afficher la même consigne par cas. Noter à l’aveugle la justesse des réponses et vérifier les modifications avec les mêmes tests indépendants. Réutiliser la session uniquement pour le couple mémorisation/reprise. Consigner le modèle effectif, le temps complet, les tours cloud, les tokens observés et les fenêtres de quota avant/après. Les valeurs de quota se lisent fenêtre par fenêtre avec l’heure de mesure et la réinitialisation. On ne somme pas les pourcentages des fenêtres et on ne les convertit pas en argent. Les mesures manquantes restent inconnues. Le comparateur vérifie les cas appariés et distingue les échecs propres à chaque moteur.

Le benchmark cloud attend une autorisation. Le script prépare et lit des fichiers JSON. Il ne lance aucun fournisseur.

## Reproduction

Depuis la racine AIEOS, les scripts s’exécutent avec la venv existante. L’option --model permet un passage distinct avec chacun des deux modèles déjà installés. Pour comparer équitablement, exécuter les moteurs l’un après l’autre sur le même modèle et répéter les passages avec un ordre alterné. Ne conserver ensemble que les chiffres produits dans les mêmes conditions de charge.

    .\.venv\Scripts\python.exe -B benchmarks/agents.py --engine aieos
    .\.venv\Scripts\python.exe -B benchmarks/agents.py --engine opencode --opencode coding_jobs/oss-integration-v251/v251/opencode.exe
    .\.venv\Scripts\python.exe -B benchmarks/routing_context.py
    .\.venv\Scripts\python.exe -B benchmarks/pair_score.py
    .\.venv\Scripts\python.exe -B benchmarks/pair_score.py --compare aieos-resultats.json codex-resultats.json

Les sorties brutes de ce passage restent privées sous coding_jobs/oss-integration-v251. Le rapport est le relevé publiable. Aucun tour cloud n’a été exécuté. Les 167 tests de non-régression ont réussi.
