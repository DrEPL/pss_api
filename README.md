# PSS Core API

Passenger Service System (PSS) Core API — type Duffel.  
Flux principal : **Search → Book → Pay → Ticket**

## 🚀 Fonctionnalités
- **Recherche de vols** : Recherche temps réel avec filtres.
- **Réservation (PNR)** : Création de réservations avec gestion des passagers (ADT, CHD, INF).
- **Paiement** : Intégration Stripe avec gestion des webhooks.
- **Émission de billets** : Génération de numéros de billets après confirmation.
- **Gestion des sièges** : Plan de cabine et assignation avec verrouillage Redis.
- **Service de Référence** : Gestion centralisée des aéroports et de la flotte (Aircraft).

## 🛠 Tech Stack
- **FastAPI** : Framework principal.
- **SQLAlchemy (Async)** : ORM avec PostgreSQL.
- **Redis** : Cache et verrous distribués.
- **Celery** : Tâches de fond (expiration des holds).
- **Stripe** : Provider de paiement.

## 📁 Structure du Projet
- `app/models/` : Modèles ORM (PostgreSQL).
- `app/schemas/` : Validation Pydantic.
- `app/routers/` : Endpoints API par module.
- `app/services/` : Logique métier.
- `db/init.sql` : Schéma de base de données.
- `docs/` : Documentation technique détaillée.

## 🚦 Démarrage
1. Configuration de l'environnement :
   ```bash
   cp .env.example .env
   ```
2. Lancement avec Docker :
   ```bash
   docker-compose up -d
   ```
3. Accès à la documentation interactive : [http://localhost:8000/docs](http://localhost:8000/docs)

## 📖 Documentation
- [Rapport Technique](docs/rapport_technique.md)
- [Spécification OpenAPI](openapi.yaml)
