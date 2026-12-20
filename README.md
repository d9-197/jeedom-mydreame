# Jeedom plugin MyDreame

Pilote les aspirateurs robots Dreame depuis Jeedom via le cloud Dreamehome.

- Partie Jeedom en PHP (`core/`, `desktop/`, `plugin_info/`).
- Démon Python (`resources/mydreamed/`) basé sur [jeedomdaemon](https://github.com/Mips2648/jeedom-daemon-py)
  et sur la couche protocole de [Tasshack/dreame-vacuum](https://github.com/Tasshack/dreame-vacuum) (MIT,
  voir `resources/mydreamed/dreame/README.md`).

État : fonctionnel (démon, compte, recherche des robots, états par MQTT, actions, nettoyage par pièce, carte, page Santé). Documentation : [docs/fr_FR/index.md](docs/fr_FR/index.md), modifications : [docs/fr_FR/changelog.md](docs/fr_FR/changelog.md). Les scripts de test des phases 0 et 5 sont dans `tools/`.

## Installation de test

Le dossier du plugin doit s'appeler `mydreame` (identifiant du plugin).
Le plus simple : dans Jeedom, Plugins > Gestion des plugins > Market, source GitHub,
utilisateur `d9-197`, dépôt `jeedom-mydreame`, branche de travail. Jeedom installe alors
le plugin dans `plugins/mydreame`.
