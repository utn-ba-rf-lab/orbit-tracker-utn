from sgp4 import omm
from sgp4.api import Satrec
from sgp4 import exporter
from orbit_predictor.sources import TLESource
from orbit_predictor.utils import datetime_from_jday
from orbit_predictor.locations import Location
from fetcher import SatTLEFetcher

from collections import defaultdict

import datetime as dt
import os
import io
import json
import logging

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s', encoding='utf-8')

logger = logging.getLogger(__name__)

DEFAULT_CFG_FILENAME = 'cfg.json'

DEFAULT_CFG_OBJ = {'global-params':{'loc-lat':0, 'loc-long':0, 'loc-elev':0}}
MAX_BYTESIZE = 8192

class CustomMemoryTLESource(TLESource):

    def __init__(self):
        self.__db = defaultdict(dict)

    def add_tle(self, sate_id, tle, epoch, alias=None):
        if (alias != None):
            self.__db[sate_id]['alias'] = alias
        elif (self.__db[sate_id].get('alias', None) == None):  
            self.__db[sate_id]['alias'] = ""

        if (self.__db[sate_id].get('tles', None) == None):
            self.__db[sate_id]['tles'] = set()
        
        self.__db[sate_id]['tles'].add((epoch, tle))

    def _get_tle(self, sate_id, date):
        if (self.__db[sate_id].get('tles') is None):
            raise LookupError(f'Missing tle data for CATID #{sate_id}, check configured sources.')
        
        candidates = self.__db[sate_id]['tles']
        winner = None
        winner_dt = float("inf")

        for epoch, candidate in candidates:
            c_dt = abs((epoch - date).total_seconds())
            if c_dt < winner_dt:
                winner = candidate
                winner_dt = c_dt

        if winner is None:
            raise LookupError("No tles in storage")

        return winner
    
    def get_name_from_id(self, sate_id) -> str:
        if (self.__db.get(sate_id, None) != None):
            return self.__db[sate_id].get('alias', "")
        return ""

class SatLoader():
    
    def __new__(cls, cfgfile='', latitude='', longitude='', elevation='', load_single_tle=False, load_satid=''):
        if not hasattr(cls, 'instance'):
            cls.instance = super(SatLoader, cls).__new__(cls)
        return cls.instance
    
    def __init__(self, cfgfile='', latitude='', longitude='', elevation='', load_single_tle=False, load_satid=''):
        logger.debug(f"[Load] Valores cargados:")
        logger.debug(f"    cfgfile = {cfgfile}")
        logger.debug(f"    latitude = {latitude}")
        logger.debug(f"    longitude = {longitude}")
        logger.debug(f"    elevation = {elevation}")
        if latitude is not None and longitude is not None and elevation is not None:
            logger.debug(f"[Load] Se cargaron valores manuales de ubicación, usando esos.")
            self.loc_lat = float(latitude)
            self.loc_long = float(longitude)
            self.loc_elev = float(elevation)
        else:     
            logger.debug(f"[Load] Cargando valores de archivo cfg.json.")
            self.__load_cfg_file(cfgfile)
        self.__load_tles_to_mem(load_single_tle, load_satid)

    def __load_cfg_file(self, cfgfile=''):
        if (cfgfile != '' and os.path.isfile(os.path.abspath(cfgfile))):
            self.__cfgfile = os.path.abspath(cfgfile)
        else:
            script_path = os.path.dirname(os.path.abspath(__file__))
            self.__cfgfile = os.path.join(script_path, DEFAULT_CFG_FILENAME)
            if not (os.path.isfile(self.__cfgfile)):
                with open(self.__cfgfile, 'w') as f:
                    json.dump(DEFAULT_CFG_OBJ, f, indent=4)

        with open(self.__cfgfile, 'r', encoding='utf-8') as f:
            contents = f.read(MAX_BYTESIZE)
            cfg = json.loads(contents)
        
        if (type(cfg) != dict):
            raise RuntimeError("Error! Root config entity is not a json object")
        
        self.__parse_global_params_from_json_obj(cfg.get('global-params', None))

    def __parse_global_params_from_json_obj(self, jsonobj):
        if (jsonobj == None):
            raise RuntimeError("¡No se encontró el archivo cfg.json!")

        lat = jsonobj.get('loc-lat', None)
        long = jsonobj.get('loc-long', None)
        elev = jsonobj.get('loc-elev', None)
        
        if (None in [lat, long, elev]):
            raise RuntimeError("¡No se encontraron las variables globales en el archivo!")
        
        self.loc_lat = float(lat)
        self.loc_long = float(long)
        self.loc_elev = int(elev)

    def __load_tles_to_mem(self, load_single_tle=False, load_satid=''):

        logger.debug(f"[Load] Cargando TLEs a memoria.")
        logger.debug(f"[Load] Generando fetcher.")
        fetcher = SatTLEFetcher()
        logger.debug(f"[Load] Generando base de datos.")
        db = CustomMemoryTLESource()

        if load_single_tle and load_satid != '':
            logger.debug(f"[Load] Cargando un único TLE para procesar el satélite {load_satid}.")
            result = fetcher.fetch_satid(load_satid)
            # logger.debug(f"L - Resultado recibido: {result}")
            # decoded_result = result.decode('UTF-8')
            # logger.debug(f"L - Resultado decodificado: {result}")
            # fileIO = io.StringIO(decoded_result)
            # for line in fileIO:
            #     logger.debug(f"L - FileIO generado: {line}")
            parsed = omm.parse_xml(result)
            # for field in parsed:
            #     logger.debug(f"L - Línea encontrada: {field}")
            fields = next(parsed, "")

            logger.debug(f"L - XML procesado: {fields}")
            sat = Satrec()
            omm.initialize(sat, fields)
            db.add_tle(
                sat.satnum, exporter.export_tle(sat), 
                datetime_from_jday(sat.jdsatepoch, sat.jdsatepochF), 
                fields.get('OBJECT_NAME', None)
            )
        else: 
            logger.debug(f"[Load] Cargando fuentes:")
            sources = fetcher.fetch_urls()
            for file in sources:
                logger.debug(f"L - Cargando archivo recibido {file}.")
                parsed = omm.parse_xml(file)
                for field in parsed:
                    logger.debug(f"L - Línea encontrada: {field}")
                fields = next(parsed, "")
                while (fields != ""):
                    sat = Satrec()
                    omm.initialize(sat, fields)
                    db.add_tle(
                        sat.satnum, 
                        exporter.export_tle(sat), 
                        datetime_from_jday(sat.jdsatepoch, sat.jdsatepochF), 
                        fields.get('OBJECT_NAME', None)
                    )
                    fields = next(parsed, "")
            
        self.__tle_src_db = db

    def get_tle_db(self) -> CustomMemoryTLESource:
        return self.__tle_src_db

    def get_location(self) -> Location:
        return Location('loc', self.loc_lat, self.loc_long, self.loc_elev)
    
