# Jeedom plugin MyDreame

Pilote les aspirateurs robots Dreame depuis Jeedom via le cloud Dreamehome.

- Partie Jeedom en PHP (`core/`, `desktop/`, `plugin_info/`).
- Démon Python (`resources/mydreamed/`) basé sur [jeedomdaemon](https://github.com/Mips2648/jeedom-daemon-py)
  et sur la couche protocole de [Tasshack/dreame-vacuum](https://github.com/Tasshack/dreame-vacuum) (MIT,
  voir `resources/mydreamed/dreame/README.md`).

État : phase 6 (démon, compte, recherche des robots, états par MQTT, actions, nettoyage par pièce, image de la carte). Le script de test de la phase 0 est dans `tools/phase0/`.

## Installation de test

Le dossier du plugin doit s'appeler `mydreame` (identifiant du plugin).
Le plus simple : dans Jeedom, Plugins > Gestion des plugins > Market, source GitHub,
utilisateur `d9-197`, dépôt `jeedom-mydreame`, branche de travail. Jeedom installe alors
le plugin dans `plugins/mydreame`.
