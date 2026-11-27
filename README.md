# Visor de tickets

Impresora térmica de mentira. Escucha ESC/POS en el puerto 9100 y muestra cada ticket en el navegador, al ancho del papel. Sirve para probar un POS sin miniprinter. Solo usa la biblioteca estándar de Python 3.

Lo usan, entre otros, Zync POS y afas-cashless. Cualquier app que mande ESC/POS por red al puerto 9100 vale.

## Uso

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m visor_tickets
```

Con el entorno activado (`source .venv/bin/activate`) los mismos comandos son `python3 -m visor_tickets` y `python3 -m pytest`.

Si `python3 -m venv` avisa que falta `ensurepip` (Debian sin el paquete `python3-venv`):

```bash
python3 -m venv --without-pip .venv
curl -sS https://bootstrap.pypa.io/get-pip.py | .venv/bin/python
.venv/bin/pip install -e ".[dev]"
```

1. Abre http://127.0.0.1:9101 en el navegador de esta PC.
2. En la app, da de alta una impresora de red con la IP de esta PC (la imprime al arrancar) y el puerto 9100.
3. Imprime un ticket de prueba.

El teléfono o la tablet tienen que alcanzar esta PC por la red. Si el firewall pregunta, abre el puerto 9100.

En Zync POS la impresora está en el menú **Impresoras** (red, IP y puerto). Zync no pregunta el estado de la térmica: manda el ticket y cierra. `--sin-papel` y `--tapa-abierta` no cambian lo que hace esa app.

En afas-cashless la impresora es la del puesto. Esa app sí pregunta el estado antes de imprimir: con `--sin-papel` o `--tapa-abierta` avisa y no manda el ticket.

## Opciones

| Opción | Qué hace |
| --- | --- |
| `--puerto 9100` | Puerto de la impresora. |
| `--web 9101` | Puerto de la página. |
| `--web-host 127.0.0.1` | Interfaz de la página. `0.0.0.0` para abrirla desde otra máquina. |
| `--carpeta DIR` | Guarda además cada ticket crudo (`.bin`). |
| `--sin-papel` | `DLE EOT` n=4 responde sin papel (`0x72`). |
| `--tapa-abierta` | `DLE EOT` n=2 responde tapa abierta (`0x16`). |

`GS r` y `ESC v` contestan el mismo byte de papel. El estado se responde en cuanto llega el comando, también si viene pegado al ticket o partido en dos lecturas.

## Qué entiende

El ESC/POS de una térmica de recibo (la familia Epson TM-T88 / TM-T20):

- Texto: salto de línea, `CR`, tabuladores (`ESC D`), alineación, negrita, doble golpe, subrayado, inverso, `ESC !`, `GS !`, fuente A/B, avance (`ESC d`, `ESC J`, `ESC 3`).
- Páginas 0, 2, 3, 4, 5, 13, 16, 17, 18 y 19 (cp437, cp850, cp860, cp863, cp865, cp857, cp1252, cp866, cp852, cp858) y el juego internacional `ESC R` (0–12).
- Corte (`GS V`, `ESC i`, `ESC m`) y cajón (`ESC p`).
- Imagen: `GS v 0`, `ESC *` (la densidad simple se dibuja al doble de ancho), `GS *` / `GS /`, y `GS ( L` / `GS 8 L` (guardar raster o columnas, imprimir el buffer, definir NV e imprimirlo en la misma sesión).
- Códigos: `GS k` (UPC, EAN, Code39, ITF, Codabar, Code93, Code128) y `GS ( k` (QR con módulo y corrección, PDF417, DataMatrix). En el navegador los dibuja bwip-js. Sin internet se ve el dato en texto.

Un comando conocido consume los bytes que le tocan aunque no se dibuje, para que el resto del ticket no salga como basura. Una conexión es un trabajo: si vienen dos tickets seguidos, se ven los dos con la marca de corte en medio.

## Qué no dibuja

El modo página (`ESC L`) no se compone: el visor avisa «Este ticket usa modo página» y sigue leyendo el resto como modo estándar. El kanji (`FS`) se consume cuando el largo es fijo y no se dibuja como glifos. Los caracteres definidos por el usuario (`ESC &`) tampoco.

## Pruebas

```bash
.venv/bin/python -m pytest
```
