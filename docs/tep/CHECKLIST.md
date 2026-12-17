# Checklist de revisión de cada bloque

## Bloqueante
- [ ] No hay secretos (claves, tokens, JSON de cuentas de servicio) en ningún archivo.
- [ ] Nada empuja al upstream ni cambia `main`.
- [ ] Los YAML de Kubernetes y de workflows son válidos; los scripts pasan `bash -n`.
- [ ] Lo que ya funcionaba en el lab 8 (charts `model`, `servicio-patron`, `ci.yml`, `deploy.yml` con sus valores por defecto) sigue funcionando igual.
- [ ] Los nombres coinciden entre piezas: Service, Secret, labels del ServiceMonitor, variables de entorno que espera la API.

## Importante
- [ ] Cada cambio de infraestructura dice por qué está (comentario corto).
- [ ] Costos: nada queda prendido sin necesidad; recursos chicos; `force_destroy` solo donde corresponde.
- [ ] Lo que Juan tiene que correr a mano está en el repaso, con el comando exacto y la salida esperada.
- [ ] El repaso explica cada concepto nuevo de alto nivel a específico y tiene preguntas con respuesta.

## Menor
- [ ] Castellano consistente, sin mezclar estilos.
- [ ] Sin archivos sueltos ni código muerto.
