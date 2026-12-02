MAKEFLAGS += --no-print-directory

COMPOSE = docker compose -f deploy/docker-compose.yml

# As tags das imagens (postgres:16, python:3.12-slim-bookworm...) recebem as
# correções de segurança sem mudar de nome. Sem o pull, o build reaproveita a
# imagem que já está na máquina, e o Dependabot não avisa porque a tag é a mesma.
#
# O nginx só lê o http.conf ao subir, e o up -d não recria o container quando
# só o arquivo montado muda: sem o restart, a configuração nova fica de fora.
build:
	@$(COMPOSE) pull --ignore-buildable && $(COMPOSE) build --pull && $(COMPOSE) up -d && $(COMPOSE) restart nginx

start:
	@$(COMPOSE) up -d

stop:
	@$(COMPOSE) down

restart:
	@$(COMPOSE) down && $(COMPOSE) up -d

backup-database:
	@mkdir -p -m 700 backups
	@umask 077; FILE="backups/portal-$$(date +%Y%m%d-%H%M%S).sql"; \
	$(COMPOSE) exec -T postgres sh -c 'pg_dump -U "$$POSTGRES_USER" -d "$$POSTGRES_DB" --no-owner --no-privileges' > "$$FILE.tmp" \
		&& mv "$$FILE.tmp" "$$FILE" || { rm -f "$$FILE.tmp"; exit 1; }

restore-database:
	@test -n "$(file)" || { echo "use: make restore-database file=backups/portal-....sql" >&2; exit 1; }
	@$(COMPOSE) exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"' < "$(file)"

create-superuser:
	@$(COMPOSE) exec django python manage.py createsuperuser
	@$(COMPOSE) exec -T django python manage.py shell < scripts/create_totp.py

create-totp:
	@$(COMPOSE) exec -T -e TOTP_USER="$(user)" django python manage.py shell < scripts/create_totp.py

protect-login:
	@$(COMPOSE) run --rm --no-deps -T -v "$(PWD)/scripts:/app/scripts" django python scripts/cloudflare_login_rule.py $(args)

create-app-role:
	@$(COMPOSE) run --rm --no-deps -T -v "$(PWD)/scripts:/app/scripts" django python scripts/create_app_role.py

migrations:
	@$(COMPOSE) run --rm --no-deps -v "$(PWD)/app:/app/app" -v "$(PWD)/journey_audit:/app/journey_audit" -v "$(PWD)/expenses:/app/expenses" django python manage.py makemigrations $(app)

run-tests:
	@$(COMPOSE) run --rm tests python -m pytest -vv $(args)

django-shell:
	@$(COMPOSE) exec django python manage.py shell

terminal:
	@$(COMPOSE) exec $(container) sh

logs:
	@$(COMPOSE) logs -f $(container)

# Carga dos clientes e fornecedores da FCFO (manage.py update_customers_vendors).
# Piloto: make customers-vendors-update args="--limit 3". A base inteira leva mais
# de 24 h: rode dentro do tmux. Parar e rodar de novo continua de onde parou.
CUSTOMERS_VENDORS = /app/media_root/atualizacao_clientes_fornecedores

customers-vendors-update:
	@$(COMPOSE) exec django python manage.py update_customers_vendors $(args)

customers-vendors-report:
	@$(COMPOSE) exec -T django sh -c 'cat $(CUSTOMERS_VENDORS).csv; echo; du -sh $(CUSTOMERS_VENDORS); ls $(CUSTOMERS_VENDORS) | wc -l'

customers-vendors-errors:
	@$(COMPOSE) exec -T django grep ',error,' $(CUSTOMERS_VENDORS).csv || echo "Nenhum erro."

customers-vendors-log:
	@test -n "$(cnpj)" || { echo "use: make customers-vendors-log cnpj=00.007.762/0001-10" >&2; exit 1; }
	@$(COMPOSE) exec -T django cat $(CUSTOMERS_VENDORS)/$$(echo "$(cnpj)" | tr -cd 0-9).log

# Os logs guardam dados bancários e de contato: mesmo cuidado do backup do banco
customers-vendors-archive:
	@mkdir -p -m 700 backups
	@umask 077; FILE="backups/clientes-fornecedores-$$(date +%Y%m%d-%H%M%S).tar.gz"; \
	$(COMPOSE) exec -T django tar czf - -C /app/media_root atualizacao_clientes_fornecedores.csv atualizacao_clientes_fornecedores > "$$FILE" \
		&& echo "$$FILE" || { rm -f "$$FILE"; exit 1; }

# Sem o CSV a próxima rodada recomeça a base inteira e gasta a cota de novo
customers-vendors-clean:
	@test "$(confirm)" = sim || { echo "apaga o CSV e os logs da carga. use: make customers-vendors-clean confirm=sim" >&2; exit 1; }
	@$(COMPOSE) exec -T django rm -rf $(CUSTOMERS_VENDORS).csv $(CUSTOMERS_VENDORS)
