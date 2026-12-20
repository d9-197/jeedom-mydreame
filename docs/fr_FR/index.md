# Plugin MyDreame

Pilote les aspirateurs robots Dreame depuis Jeedom, via le cloud **Dreamehome**
(le compte de l'application Dreamehome). Testé avec un DreameBot D10s Plus
(`dreame.vacuum.r2240`) ; les autres modèles pris en charge par
[Tasshack/dreame-vacuum](https://github.com/Tasshack/dreame-vacuum) devraient
fonctionner, sans garantie. Toutes les fonctions ne sont pas disponibles sur tous
les modèles : une commande que le robot ne gère pas est ignorée (voir le log).

Les comptes Mi Home (Xiaomi), Mova et Trouver ne sont pas gérés.

## Installation

1. Installez le plugin dans le dossier `plugins/mydreame` (le nom du dossier doit
   être l'identifiant du plugin).
2. Activez-le, puis lancez l'installation des dépendances. Python 3.11 ou plus
   récent est nécessaire (Debian 12).
3. Renseignez au moins un compte (voir ci-dessous) : le démon démarre seul ensuite.

## Configuration

Dans la page de configuration du plugin (qui donne aussi les liens vers cette
documentation et le journal des modifications) :

- **Compte Dreamehome 1** : e-mail, mot de passe et région (`eu` pour l'Europe) ;
- **Comptes 2 et 3** (facultatifs) : mêmes champs, pour des robots rattachés à
  d'autres comptes ;
- **Port du socket** du démon (55071 par défaut, à changer seulement en cas de conflit).

L'état de chaque compte s'affiche sous ses champs, et la liste des appareils
indique le compte de chacun. Les mots de passe sont transmis au démon par son
socket local, jamais en ligne de commande.

## Ajouter un robot

Sur la page du plugin, **Rechercher les robots** liste les appareils des comptes.
**Créer** ajoute l'équipement ; ses commandes sont créées à l'enregistrement.

## Commandes

| Commande | Type | Rôle |
|---|---|---|
| État, Statut, Erreur | info | Libellés en français ; les codes bruts sont dans les commandes « Code … » (masquées) |
| Batterie, En charge, En ligne | info | |
| Durée du nettoyage, Surface nettoyée | info | Dernier nettoyage |
| Brosse principale, Brosse latérale, Filtre, Capteurs | info | Usure restante en % (et en heures pour les brosses et le filtre) |
| RAZ brosse principale, RAZ brosse latérale, RAZ filtre, RAZ capteurs | action | Remise à zéro après remplacement ou nettoyage |
| Carte | info | Carte interactive (voir plus bas) |
| Démarrer, Pause, Arrêter, Retour à la base, Localiser | action | |
| Régler la puissance, Régler le débit d’eau | action (liste) | |
| Régler le volume | action (curseur) | Volume de la voix du robot, 0 à 100 |
| Verrouillage enfant, Verrouiller, Déverrouiller | info / action | Verrouille les boutons du robot |
| Ne pas déranger, début, fin | info | Plage horaire où le robot ne démarre pas seul |
| Activer / Désactiver ne pas déranger | action | |
| Régler le début / la fin ne pas déranger | action (message, masquée) | Heure `HH:MM` |
| Nettoyer une pièce | action (liste) | Lance le nettoyage de la pièce choisie |
| Nettoyer des pièces | action (message, masquée) | Pour les scénarios : voir ci-dessous |
| Nettoyer des zones, Aller à un point | action (message, masquée) | Pour les scénarios : voir ci-dessous |
| Changer de carte | action (liste) | Choisit la carte (l'étage) parmi les cartes enregistrées |
| Modifier la carte | action (message, masquée) | Édition de la carte : voir plus bas |
| Relire la carte | action | Redemande la carte et la liste des pièces |
| Rafraîchir | action | Relit toutes les valeurs |

Les valeurs arrivent en direct par MQTT et sont relues toutes les 10 minutes.

### Depuis un scénario

- **Nettoyer des pièces** : les pièces séparées par des virgules ou des
  points-virgules, par nom (sans tenir compte des majuscules) ou par numéro :
  `Cuisine, Salon` ou `2;7`. La commande **Pièces** (masquée) donne les numéros.
- **Nettoyer des zones** : rectangles en millimètres dans le repère du robot,
  `[[x0,y0,x1,y1],[x0,y0,x1,y1]]` ou `x0,y0,x1,y1`. Côté minimal : 10 cm.
- **Aller à un point** : `x,y` en millimètres.
- **Régler le début / la fin ne pas déranger** : `22:00`.

Le plus simple pour obtenir des coordonnées est de tracer la zone sur la carte du
widget, puis de lire la commande envoyée dans le log `mydreame` (niveau debug).

La puissance et le débit d’eau utilisés sont les réglages en cours du robot.

## Carte

Le démon dessine une image à partir de la carte du robot : pièces colorées et
nommées, murs, zones interdites (rouge), zones sans serpillière (violet), murs
virtuels (trait rouge), base, robot et dernier trajet. Elle est relue au
démarrage, sur **Relire la carte**, quand le robot signale une nouvelle carte, et
toutes les 45 secondes environ tant que le robot se déplace.

Au-dessus de la carte, choisissez ce que fait un clic :

- **Pièces** : cliquez sur les pièces (un second clic en retire une), puis
  **Nettoyer la sélection** ; elles sont nettoyées dans l'ordre des clics.
- **Zone** : tracez un ou plusieurs rectangles, puis **Nettoyer les zones**.
- **Point** : cliquez sur un point, puis **Aller à ce point**. Pour les robots sans
  fonction « croisière » (dont le D10s Plus), le robot fait un petit nettoyage
  silencieux de 10 cm autour du point, comme le fait Tasshack.

**Effacer** vide la sélection ou les tracés.

### Plusieurs cartes (étages)

Si le robot a plusieurs cartes enregistrées, **Changer de carte** les liste et
permet de passer de l'une à l'autre.

### Édition de la carte

> **Attention : sauvegardez d'abord la carte dans l'application Dreamehome.**
> Ces modifications sont envoyées au robot et changent sa carte enregistrée. Une
> modification mal comprise par le robot peut abîmer la carte ; seule une
> sauvegarde faite dans l'application permet de revenir en arrière.

La liste **Édition…** au-dessus de la carte propose :

- **Renommer une pièce** : cliquez sur la pièce et saisissez le nom ;
- **Fusionner deux pièces** : cliquez sur deux pièces voisines, puis **Fusionner** ;
- **Découper une pièce** : tracez la ligne de découpe, son milieu dans la pièce ;
- **Ajouter une zone interdite / sans serpillière** : tracez le rectangle ;
- **Ajouter un mur virtuel** : tracez le trait ;
- **Supprimer zones et murs virtuels** : les retire tous.

Chaque modification demande une confirmation. Elles sont refusées pendant que le
robot se déplace. La carte est relue quelques secondes après.

Depuis un scénario, la commande **Modifier la carte** prend un message JSON, par
exemple `{"op":"rename","room":3,"name":"Bureau"}`, `{"op":"merge","rooms":[3,4]}`,
`{"op":"split","room":3,"line":[x0,y0,x1,y1]}`,
`{"op":"add_no_go","coords":[x0,y0,x1,y1]}` (ou `add_no_mop`, `add_wall`),
`{"op":"clear_virtual"}`.

L'image est enregistrée dans le dossier temporaire du plugin, hors du site web, et
n'est servie qu'aux utilisateurs connectés à Jeedom.

## Disposition de la tuile

À l'enregistrement de l'équipement, la tuile passe en disposition « tableau » :
carte et commandes en haut, dernier nettoyage et usure au milieu, volume,
verrouillage et « ne pas déranger » en bas. Elle est réappliquée seulement quand
une nouvelle version du plugin la change ; vous pouvez la modifier dans la
configuration avancée de l'équipement.

## Dépannage

- **Page Santé** : état du démon, de chaque compte et dernière nouvelle de chaque robot.
- **Log `mydreame_daemon`** : connexion, MQTT, actions, lecture et modification de
  la carte. Les identifiants des robots y sont masqués.
- **Erreur « Retirer la serpillière »** (code 68) : avertissement du robot, pas une
  panne.
- **Une action ne répond pas** : le cloud renvoie parfois « pas d'accusé de
  réception » alors que l'ordre est exécuté ; l'état réel arrive par MQTT.

## Licence et crédits

Plugin sous licence AGPL. La couche protocole (`resources/mydreamed/dreame/`),
le format de la carte et les commandes de nettoyage et d'édition viennent de
Tasshack/dreame-vacuum, sous licence MIT.
