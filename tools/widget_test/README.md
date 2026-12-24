# Test du widget de la carte

Test Playwright du widget `core/template/dashboard/cmd.info.string.map.html` sur une
Jeedom simulée (objet `jeedom.cmd` remplacé, `mydreameMap.php` servi par le test) et
une carte fictive dessinée par `map_render.py` du démon.

```
python3 -I make_map.py /tmp/mapw 0
node test_widget.js /tmp/mapw /tmp/captures   # le 2e argument (captures) est facultatif
```

Il vérifie que la barre d'outils s'affiche, que chaque mode (pièces, zone, point,
édition) envoie la bonne commande avec des coordonnées cohérentes, et qu'un fichier
de zones d'une ancienne version affiche le message « Relire la carte ».
Il ne vérifie ni Jeedom réel, ni le démon, ni le robot.
