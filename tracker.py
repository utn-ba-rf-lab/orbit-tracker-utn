from loader import SatLoader
from orbit_predictor.predictors import TLEPredictor
from types import SimpleNamespace
import datetime as dt
import io
import sys
import time
import math
import concurrent.futures
import subprocess
import logging
import argparse

# Configure logging to a file
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s', encoding='utf-8')

logger = logging.getLogger(__name__)

TIMEZONE = dt.timezone(dt.timedelta(hours=-3))

DELTA_PER_MOVEMENT = dt.timedelta(seconds=10)

def print_easycomm_ii(file, azimuth, elevation) -> str:
    azim_round = round(azimuth, 1) 
    elev_round = round(elevation, 1) 
    result = f"AZ{azim_round} EL{elev_round}\n"
    with open(file, 'a') as f:
        f.write(result)
    return result

def print_csv(file, azimuth, elevation) -> str:
    azim_round = round(azimuth, 1) 
    elev_round = round(elevation, 1) 
    result = f"{azim_round}, {elev_round}\n"
    with open(file, 'a') as f:
        f.write(result)
    return result

def print_dummy(file, azimuth, elevation) -> str:
    logger.debug(f"[*] Esto imprimiría un formato si lo hubiese")
    return ""

def main() -> None:
    logger.debug(f"[*] Preparando argumentos.")
    parser = argparse.ArgumentParser(prog = "orbit-tracker-utn", description = "Seguidor de satélites")

    parser.add_argument('--satid', required = True, help = "ID del satélite a seguir", type=int)
    parser.add_argument('--aos', help = "Tiempo de arribo de la señal", type=lambda s: dt.datetime.fromisoformat(s))
    parser.add_argument('--los', help = "Tiempo de perdida de la señal", type=lambda s: dt.datetime.fromisoformat(s))
    parser.add_argument('--dt', help = "Cantidad de segundos entre cada paso", type=lambda s: dt.timedelta(seconds=float(s)))
    parser.add_argument('--lat', help = "Latitud de la locación desde la cual seguir el satélite", type=float)
    parser.add_argument('--long', help = "Longitud de la locación desde la cual seguir el satélite", type=float)
    parser.add_argument('--elev', help = "Elevación de la locación desde la cual seguir el satélite", type=float)
    parser.add_argument('--esperar', help = "Esperar a que el satélite llegue a su AOS para procesar", action='store_true')
    parser.add_argument('--real', help = "Esperar en cada paso para imprimir en tiempo real el seguimiento", dest='tiempo_real', action='store_true')
    parser.add_argument('--diferido', help = "Ejecutar de corrido el proceso sin esperar", dest='tiempo_real', action='store_false')
    parser.add_argument('--archivo', help = "Archivo donde dejar el resultado", type=str)
    parser.add_argument('--formato', help = "Formato del archivo resultante", type=str)
    parser.add_argument('--min-elev', help = "Mínimo de la máxima elevación de la próxima pasada esperada", type=float)
    
    args = parser.parse_args(sys.argv[1:])

    if args.archivo is not None:
        match args.formato:
            case 'easycomm_ii':
                open(args.archivo, 'w')
                impresora = print_easycomm_ii
            case 'csv':
                with open(args.archivo, 'w') as f:
                    f.write("Azimuth, Elevation\n")
                impresora = print_csv
            case None:
                logger.error(f"[*] No se indicó formato, por favor eliga uno.")
                sys.exit(1)
            case _:
                logger.error(f"[*] Formato sin implementar, abortando.")
                sys.exit(1)
    else:
        impresora = print_dummy

    logger.info(f"[*] Iniciando componentes de orbit-predictor.")
    # Carga el SatLoader del paquete.
    logger.debug(f"    Cargando SatLoader.")
    loader = SatLoader(latitude=args.lat, longitude=args.long, elevation=args.elev, load_single_tle=True, load_satid=args.satid)
    # Consigue los ultimos TLEs de la base de datos.
    logger.debug(f"    Cargando los últimos TLEs.")
    tles = loader.get_tle_db()
    # Consigue la ubicación actual de la configuración.
    logger.debug(f"    Cargando ubicación.")
    loc = loader.get_location()
    # Consigue el predictor del satélite a seguir.
    logger.debug(f"    Cargando satélite a seguir.")
    pred = tles.get_predictor(args.satid)

    current_time = dt.datetime.now(tz=dt.timezone.utc)

    if args.aos is None:
        logger.info(f"[*] No se informó la pasada a seguir, se utilizará la próxima pasada a partir de {current_time.astimezone(TIMEZONE)}")
        satpass = pred.get_next_pass(loc, when_utc=current_time, max_elevation_gt=(args.min_elev or 0))
    elif args.los is None: 
        logger.info(f"[*] No se informó el LOS de la pasada a seguir, se buscará la próxima pasada a partir de {args.aos}")
        satpass = pred.get_next_pass(loc, when_utc=args.aos, max_elevation_gt=(args.min_elev or 0))
    else:
        logger.debug(f"[*] Usando pasada informada.")
        satpass = SimpleNamespace(aos=args.aos, los=args.los)
    
    if args.dt is None:
        logger.debug(f"[*] No se encontró el parametro de segundos por paso.")
        time_step = DELTA_PER_MOVEMENT
    else:
        logger.debug(f"[*] Se encontró el parametro de segundos por paso.")
        time_step = args.dt

    deltatime = satpass.los - satpass.aos

    cant_pasos = math.ceil(deltatime / time_step)

    logger.info(f"[*] Se recibieron los parámetros correctamente.")
    logger.info(f"    Se va a perseguir el satélite {args.satid}.")
    logger.info(f"    Este se va a seguir desde {satpass.aos.astimezone(TIMEZONE).strftime("%X")} hasta {satpass.los.astimezone(TIMEZONE).strftime("%X")} en {cant_pasos} pasos de {time_step.total_seconds()} segundos cada uno.")
    
    if args.esperar:
        logger.info(f"[*] Esperando hasta que sea la hora {satpass.aos.astimezone(TIMEZONE).strftime("%X")}.")
        time.sleep((satpass.aos - current_time).total_seconds())

    for i in range(0, cant_pasos):
        tiempo_paso = satpass.aos + time_step * i
        position = pred.get_position(when_utc=tiempo_paso)
        logger.info(f"[*] Posición en el momento {tiempo_paso.astimezone(TIMEZONE)} de {args.satid}: {tuple(round(x, 1) for x in position.position_ecef)}")
        azimuth, elevation = loc.get_azimuth_elev(position)
        azimuth_d, elevation_d = loc.get_azimuth_elev_deg(position)
        logger.info(f" -  Azimuth y elevación de {args.satid} con respecto a {loc}: ")
        logger.info(f"    Azimuth: {azimuth} rad | {azimuth_d} deg ")
        logger.info(f"    Elevación: {elevation} rad | {elevation_d} deg")
        impresora(args.archivo, azimuth_d, elevation_d)
        if args.tiempo_real:
            time.sleep(time_step.total_seconds())
    return

if __name__ == "__main__":
    main()
