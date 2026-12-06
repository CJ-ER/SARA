# Desplegar SARA como producto en tu propio servidor

Objetivo: SARA funcionando como un producto real, multiusuario, con las
conversaciones **persistentes** (no se pierden aunque pase tiempo o se reinicie
el servidor), y accesible por un enlace que puedas pasar a tu gente.

Requisitos en el servidor: Docker + Docker Compose, y Tailscale (para el enlace
público). Todo se ejecuta **en el servidor** (`serv`).

## 1. Traer el código y arrancar

```bash
# En el servidor, en tu carpeta de proyectos:
git clone https://github.com/CJ-ER/sara.git sara-publico
cd sara-publico
git checkout cloud

# Arrancar en modo producto (multiusuario, datos persistentes):
docker compose -f docker-compose.publico.yml up -d --build

# Comprobar que responde en local:
curl -s http://127.0.0.1:8765/api/salud
```

Las conversaciones viven en el volumen Docker `sara-publico_sara-datos`, que
sobrevive a `down`, a `--build` y a reinicios del servidor.

## 2. Publicar el enlace con Tailscale Funnel (HTTPS, gratis)

Funnel expone el puerto local 8765 en una URL pública HTTPS del tipo
`https://<nombre-del-servidor>.<tu-tailnet>.ts.net`.

```bash
# Requiere que Funnel esté habilitado en la consola de administración de Tailscale
# (Access controls → nodeAttrs → attr "funnel" para este nodo) y HTTPS activado.
sudo tailscale funnel --bg 8765

# Ver la URL pública y el estado:
tailscale funnel status
```

Esa URL es la que pasas a tus amigos. Al entrar, cada uno configura sus propias
IA/claves (se quedan en su navegador) y ya pueden usar SARA.

### Alternativa: solo para tu tailnet (privado)

Si prefieres que solo entren dispositivos de tu Tailscale (no Internet abierto):

```bash
sudo tailscale serve --bg 8765
tailscale serve status
```

## 3. Proteger el enlace (opcional, recomendado si es público)

Para que el enlace no quede abierto a cualquiera, pon una contraseña compartida:
en `docker-compose.publico.yml`, descomenta `SARA_TOKEN` (una contraseña larga) y
quita la línea `SARA_PERMITIR_SIN_TOKEN`. Luego:

```bash
docker compose -f docker-compose.publico.yml up -d
```

## 4. Actualizar a una versión nueva

```bash
cd sara-publico
git pull
docker compose -f docker-compose.publico.yml up -d --build
# Los datos (conversaciones) se conservan.
```

## 5. Copia de seguridad de las conversaciones

```bash
docker run --rm -v sara-publico_sara-datos:/datos -v "$PWD":/backup alpine \
  tar czf /backup/sara-datos-$(date +%F).tgz -C /datos .
```
