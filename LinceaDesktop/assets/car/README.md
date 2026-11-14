# Modèle « voiture » du montage

Dépose ici `car.pt` : un YOLO **générique COCO** (classes voiture, bus, camion), par exemple
`yolo11n.pt` ou `yolo11s.pt` renommé. Il sert à l'option **Suivre la voiture** de la page Monter
(`montage_engine.car_extent`) : la coupe s'ouvre dès que la voiture apparaît et se ferme quand
elle a disparu, au lieu de suivre la seule lecture du numéro.

- Ce n'est pas le modèle du tri : il ne doit PAS aller dans `classifier/src/models/` (cette liste
  est proposée à l'utilisateur pour trier).
- Embarqué par `Lincea.spec` (dossier `car/` de l'application) quand `car.pt` existe.
- Absent : la case est grisée dans l'application. `LINCEA_CAR_MODEL=<fichier.pt>` en force un autre (tests).
