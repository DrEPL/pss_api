# PSS Core API — Rapport Technique

> **Passenger Service System** complet, type Duffel  
> Stack : FastAPI · PostgreSQL 15 · Redis 7 · Celery · Docker · JWT

---

## 1. Architecture Générale

```mermaid
graph LR
    subgraph Client
      C[Frontend / Agents / OTA]
    end
    subgraph API["API Layer - FastAPI"]
      GW(Gateway + JWT Auth)
      FR[/flights]
      BR[/bookings]
      PR[/payments]
      TR[/tickets]
      SR[/seats]
      AR[/airports]
    end
    subgraph Core["PSS Core Services"]
      BS[Booking Service]
      PS[Payment Service]
      TS[Ticketing Service]
      SS[Seat Service]
    end
    subgraph Infra
      PG[(PostgreSQL 15)]
      RD[(Redis 7)]
    end
    subgraph Workers
      CW[Celery Worker]
      CB[Celery Beat]
    end
    C -->|HTTPS + JWT| GW
    GW --> FR & BR & PR & TR & SR & AR
    BR --> BS --> PG & RD
    PR --> PS --> PG & RD
    TR --> TS --> PG
    SR --> SS --> RD
    CB -->|cron 5min| CW --> PG & RD
```

---

## 2. États du PNR (State Machine)

```mermaid
stateDiagram-v2
    [*] --> HELD : POST /bookings
    HELD --> CONFIRMED : Webhook payment_intent.succeeded
    HELD --> CANCELLED : Paiement échoué / annulation manuelle
    HELD --> EXPIRED : TTL expiré - worker Celery
    CONFIRMED --> TICKETED : Émission billets automatique
    CONFIRMED --> CANCELLED : Annulation post-paiement
    TICKETED --> [*]
    CANCELLED --> [*]
    EXPIRED --> [*]
```

---

## 3. Flux Principal Book → Pay → Ticket

```
1. GET /flights/search?origin=CDG&destination=JFK&date=2026-07-01
   ← Liste de vols avec prix

2. POST /bookings
   → PNR "ABC123" créé (HELD), hold Redis 12h

3. PATCH /seats/assign  { pnr, passenger_id, seat_number: "12A" }
   → Redis lock 15 min

4. POST /payments/init  { pnr: "ABC123", amount: 850.08 }
   ← { payment_intent_id, client_secret }

5. [Stripe.js: client finalise le paiement]

6. POST /payments/webhook  { type: "payment_intent.succeeded" }
   → PNR: HELD → CONFIRMED → TICKETED
   → Tickets émis, hold Redis supprimé

7. GET /tickets/ABC123
   ← [ { ticket_number: "074-0000100001", status: "ISSUED" } ]
```

---

## 4. Règles Métier

| Règle | Implémentation |
|-------|---------------|
| Aucun ticket sans paiement | Guard dans `issue_tickets()` |
| Pas de double siège | Redis `SET NX` + SQL `UNIQUE` |
| Hold TTL configurable | `HOLD_TTL_HOURS` env var (défaut 12h) |
| INF ≤ ADT count | Validator Pydantic |
| Idempotency | Header `Idempotency-Key` + DB `UNIQUE` |
| Inventory atomique | `SELECT ... FOR UPDATE` / fonction SQL |
| Audit complet | Trigger PostgreSQL sur changement statut |

---

## 5. Structure du Projet

```
pss_api/
├── docker-compose.yml       ← PostgreSQL, Redis, FastAPI, Celery
├── openapi.yaml             ← Spec OpenAPI 3.1 complète
├── .env.example             ← Variables d'environnement
├── db/init.sql              ← Schéma PostgreSQL + seed data
├── tests/test_pss_api.py    ← 9 cas de test
└── app/
    ├── main.py              ← FastAPI app (lifespan, CORS, Prometheus)
    ├── core/
    │   ├── config.py        ← Settings pydantic-settings
    │   ├── database.py      ← AsyncSQLAlchemy engine
    │   ├── redis_client.py  ← Redis pool + RedisKeys
    │   └── security.py      ← JWT + OAuth2 deps
    ├── models/pss.py        ← ORM: PNR, Passenger, Payment, Ticket, Flight
    ├── schemas/pss.py       ← Pydantic v2 schemas
    ├── services/pss_service.py ← Business logic
    ├── routers/             ← auth, flights, bookings, payments, tickets, seats, airports
    └── workers/celery_app.py ← Expiration PNR (cron 5min)
```

---

## 6. Variables d'Environnement Clés

| Variable | Défaut | Description |
|----------|--------|-------------|
| `DATABASE_URL` | `postgresql+asyncpg://...` | URL async DB |
| `REDIS_URL` | `redis://redis:6379/0` | Redis |
| `JWT_SECRET` | *(à définir)* | Min 32 chars |
| `HOLD_TTL_HOURS` | `12` | TTL hold PNR |
| `STRIPE_SECRET_KEY` | `sk_test_...` | Clé Stripe sandbox |
| `STRIPE_WEBHOOK_SECRET` | `whsec_...` | Vérification webhook |

---

## 7. Démarrage Rapide

```bash
cp .env.example .env
docker-compose up -d
curl http://localhost:8000/health
# Docs: http://localhost:8000/docs

# JWT token
curl -X POST http://localhost:8000/auth/token \
  -d "username=admin&password=admin123"

# Simuler webhook (dev, sans vérification signature)
curl -X POST http://localhost:8000/payments/webhook \
  -H "Content-Type: application/json" \
  -d '{"type":"payment_intent.succeeded","id":"evt_001",
       "data":{"object":{"id":"pi_123","metadata":{"pnr":"ABC123"},
       "amount":85000,"currency":"eur"}}}'
```

---

## 8. Stratégie de Tests (9 cas)

| ID | Scénario | Résultat attendu |
|----|----------|-----------------|
| TC-001 | Flux complet (carte valide) | PNR `TICKETED`, tickets émis |
| TC-002 | Paiement refusé | PNR `CANCELLED`, hold supprimé |
| TC-003 | TTL expiré | Worker → PNR `EXPIRED` |
| TC-004 | Double `Idempotency-Key` | `409 Conflict` |
| TC-005 | Race condition siège | 2ème requête → `409 Conflict` |
| TC-006 | INF sans adult_id | `422 Unprocessable Entity` |
| TC-007 | Booking sans adulte | `422 Unprocessable Entity` |
| TC-008 | Webhook signature invalide | `400 Bad Request` |
| TC-009 | Auth manquante | `401 Unauthorized` |

```bash
cd pss_api/app
pytest ../tests/ -v --cov=. --cov-report=html
```

---

## 9. Diagramme de Classes

```mermaid
classDiagram
    class PNR {
        +String pnr_code
        +PNRStatus status
        +Decimal total_amount
        +DateTime hold_expires_at
    }
    class Passenger {
        +PassengerType type
        +Date date_of_birth
    }
    class BookingItem {
        +Int segment_index
        +CabinClass cabin_class
        +Decimal fare_amount
    }
    class Payment {
        +String provider_intent_id
        +PaymentStatus status
    }
    class Ticket {
        +String ticket_number
        +TicketStatus status
    }
    class Flight {
        +String flight_number
        +String origin (FK)
        +String destination (FK)
        +Int aircraft_id (FK)
        +Int eco_available
    }
    class Airport {
        +String iata_code (PK)
        +String name
        +String city
        +String country
    }
    class Aircraft {
        +Int id (PK)
        +String iata_code
        +String name
    }

    PNR "1" --> "1..*" Passenger
    PNR "1" --> "1..*" BookingItem
    PNR "1" --> "0..*" Payment
    PNR "1" --> "0..*" Ticket
    BookingItem "*" --> "1" Flight
    Ticket "*" --> "1" Passenger
    Passenger "0..1" --> "0..1" Passenger : INF→ADT
    Flight "*" --> "1" Airport : origin
    Flight "*" --> "1" Airport : destination
    Flight "*" --> "0..1" Aircraft : aircraft
```

---

## 10. Recommandations Opérationnelles

- **Monitoring** : Prometheus `/metrics` + Grafana dashboards + Sentry
- **Sécurité** : HTTPS obligatoire, CORS restrictif, Stripe signature en prod
- **Scaling** : Celery workers horizontaux, pool DB ajustable
- **Backups** :
  ```bash
  docker exec pss_postgres pg_dump -U pss_user pss_db > backup.sql
  docker exec pss_redis redis-cli BGSAVE
  ```
- **Hold TTL** : recommandé 12h max (paiements asynchrones acceptés jusqu'à 72h si `HOLD_TTL_HOURS=72`)
- **Worker expiration** : Celery Beat toutes les 5 min → annule les PNR HELD expirés et libère l'inventaire

## 11. Commandes Docker

```bash
docker compose up -d  # Démarrer
docker compose down -v  # Arrêter et supprimer les volumes (BDD + Redis)
docker compose down  # Arrêter sans supprimer les volumes
docker compose logs -f  # Suivre les logs
docker compose restart  # Redémarrer
docker exec -it pss_api_fastapi bash  # Accéder au conteneur
docker exec -it pss_postgres psql -U pss_user pss_db  # Accéder à la DB
```


## 12. Stripe CLI

```bash
stripe login
stripe listen --forward-to localhost:8000/payments/webhook

# Payment confirmed in UI
stripe payment_intents confirm {PI_ID} --payment-method=pm_card_visa --return-url=http://localhost:8000
```
