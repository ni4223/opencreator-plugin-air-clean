# Chamber air clean: [oc_air_clean]
#
# After a print that used the chamber heater: run the inner (carbon) fan with
# the exhaust off. With exhaust_minutes set, then wait until the chamber has
# cooled and run the exhaust fan, so no cold air is pulled over a hot print. The on/off switch shows as output_pin auto_air_clean.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging

SWITCH = 'auto_air_clean'
SAVED_KEY = 'oc_' + SWITCH
# Set with OC_AIR_CLEAN_SET; a saved value wins over the config
SPEED_KEY = 'oc_air_clean_speed'
CLEAN_KEY = 'oc_air_clean_minutes'
EXHAUST_KEY = 'oc_air_clean_exhaust'
CHECK_TIME = 2.
END_EVENTS = ('complete_printing', 'cancelled_printing', 'error_printing',
              'reset')
# WAITING: the print ended, but its end or cancel macro is still running (it
# turns the fans off) or the chamber heater is still on.
IDLE, WAITING, CLEANING, EXHAUSTING = 'idle', 'waiting', 'cleaning', 'exhausting'


class OCAirClean:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.inner_name = config.get('inner_fan', 'chamber_loop_fan')
        self.exhaust_name = config.get('exhaust_fan', 'chamber_fan')
        self.heater_name = config.get('heater', 'chamber_heater')
        self.clean_minutes = config.getfloat('clean_minutes', 30., minval=0.)
        self.exhaust_minutes = config.getfloat('exhaust_minutes', 0., minval=0.)
        # Above any normal room, or the inner fan would never stop
        self.exhaust_below = config.getfloat('exhaust_below', 45., minval=35.)
        self.inner_speed = config.getfloat(
            'inner_speed', .1, above=0., maxval=1.)
        self.exhaust_speed = config.getfloat(
            'exhaust_speed', .2, above=0., maxval=1.)
        self.enabled = config.getboolean(SWITCH + '_default', True)
        self.inner = self.exhaust = self.heater = None
        self.printing = self.used = False
        self.print_speed = 0.  # the inner fan's last speed in the print
        self.phase = IDLE
        self.phase_start = self.phase_end = 0.
        self.run_exhaust_minutes = self.exhaust_minutes
        self.printer.add_object('output_pin ' + SWITCH, SwitchStatus(self))
        self.printer.register_event_handler('klippy:connect', self._connect)
        self.printer.register_event_handler('klippy:ready', self._ready)
        # Also sent on every resume
        self.printer.register_event_handler(
            'print_stats:start_printing', self._print_started)
        for name in END_EVENTS:
            self.printer.register_event_handler(
                'print_stats:' + name, self._print_ended)
        self.gcode.register_mux_command(
            'SET_PIN', 'PIN', SWITCH, self.cmd_switch)
        self.gcode.register_command(
            'OC_AIR_CLEAN_START', self.cmd_start,
            desc='Clean the chamber air now; CLEAN= and EXHAUST= set minutes')
        self.gcode.register_command(
            'OC_AIR_CLEAN_STOP', self.cmd_stop,
            desc='Stop cleaning the chamber air')
        self.gcode.register_command(
            'OC_AIR_CLEAN_SET', self.cmd_set,
            desc='Save SPEED= (0-1), CLEAN= and EXHAUST= (minutes)')
        self.gcode.register_command(
            'OC_AIR_CLEAN_STATUS', self.cmd_status,
            desc='Report what the chamber air clean is doing')

    def _connect(self):
        self.inner = self._find('fan_generic ' + self.inner_name).fan
        self.exhaust = self._find('fan_generic ' + self.exhaust_name).fan
        self.heater = self._find('heater_generic ' + self.heater_name)

    def _find(self, name):
        obj = self.printer.lookup_object(name, None)
        if obj is None:
            raise self.printer.config_error('oc_air_clean: no [%s]' % (name,))
        return obj

    def _ready(self):
        saved = self.printer.lookup_object('save_variables', None)
        if saved is not None:
            values = saved.allVariables
            if values.get(SAVED_KEY) in (0, 1):
                self.enabled = bool(values[SAVED_KEY])
            self.inner_speed = values.get(SPEED_KEY, self.inner_speed)
            self.clean_minutes = values.get(CLEAN_KEY, self.clean_minutes)
            self.exhaust_minutes = values.get(
                EXHAUST_KEY, self.exhaust_minutes)
        self.reactor.register_timer(self._check, self.reactor.NOW)

    def _print_started(self):
        if not self.printing:
            self.printing, self.used = True, False
            self.print_speed = 0.
            self._stop('a print started')

    def _print_ended(self):
        # A cancel can be followed by a second end event; the first counts.
        if self.printing:
            self.printing = False
            if self.used and self.enabled:
                self.phase = WAITING

    def _check(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        temp, target = self.heater.get_temp(eventtime)
        if self.printing:
            speed = self.inner.get_status(eventtime)['speed']
            if speed:
                self.print_speed = speed
            # Not the inner fan: the slicer's aux cooling (M106 P2) runs it in
            # most PLA and PETG prints too
            if target:
                self.used = True
        elif self.phase == WAITING:
            if not target and not self.gcode.get_mutex().test():
                self._begin(eventtime, self.clean_minutes, self.exhaust_minutes,
                            max(self.print_speed, self.inner_speed))
        elif self.phase != IDLE and target:
            self._stop('the chamber heater was turned on')
        elif self.phase == CLEANING:
            if eventtime < self.phase_end:
                pass
            elif not self.run_exhaust_minutes:
                self._stop('done')
            # A failed sensor reads 0 or less; that isn't a cool chamber
            elif 0. < temp < self.exhaust_below:
                self.phase = EXHAUSTING
                self.phase_end = eventtime + self.run_exhaust_minutes * 60.
                self.inner.set_speed(0.)
                self.exhaust.set_speed(self.exhaust_speed)
                self._say('exhaust on for %.0f min' % self.run_exhaust_minutes)
        elif self.phase == EXHAUSTING and eventtime >= self.phase_end:
            self._stop('done')
        return eventtime + CHECK_TIME

    def _begin(self, eventtime, clean_minutes, exhaust_minutes, speed):
        self.phase = CLEANING
        self.phase_start = eventtime
        self.phase_end = eventtime + clean_minutes * 60.
        self.run_exhaust_minutes = exhaust_minutes
        self.exhaust.set_speed(0.)
        self.inner.set_speed(speed)
        message = 'inner fan at %.0f%% for %.0f min' % (
            speed * 100., clean_minutes)
        if exhaust_minutes:
            message += (', then until the chamber is below %.0f C'
                        % self.exhaust_below)
        self._say(message)

    def _stop(self, reason):
        running = self.phase in (CLEANING, EXHAUSTING)
        self.phase = IDLE
        if running:
            self.inner.set_speed(0.)
            self.exhaust.set_speed(0.)
            self._say('stopped, ' + reason if reason != 'done' else reason)

    def _say(self, message):
        logging.info('oc_air_clean: %s', message)
        self.gcode.respond_info('Air clean: ' + message)

    def _save(self, key, value):
        if self.printer.lookup_object('save_variables', None) is not None:
            self.gcode.run_script_from_command(
                'SAVE_VARIABLE VARIABLE=%s VALUE=%s' % (key, value))

    def cmd_switch(self, gcmd):
        enabled = gcmd.get_float('VALUE', minval=0., maxval=1.) > 0.
        if enabled != self.enabled:
            self.enabled = enabled
            self._save(SAVED_KEY, int(enabled))
        if not enabled:
            self._stop('switched off')
        gcmd.respond_info('%s %s' % (
            SWITCH, 'enabled' if enabled else 'disabled'))

    def cmd_start(self, gcmd):
        clean = gcmd.get_float('CLEAN', self.clean_minutes, minval=0.)
        exhaust = gcmd.get_float('EXHAUST', self.exhaust_minutes, minval=0.)
        eventtime = self.reactor.monotonic()
        if self.printing:
            raise gcmd.error('Air clean: not while printing')
        if self.heater.get_temp(eventtime)[1]:
            raise gcmd.error('Air clean: turn the chamber heater off first')
        self._begin(eventtime, clean, exhaust, self.inner_speed)

    def cmd_set(self, gcmd):
        speed = gcmd.get_float('SPEED', None, above=0., maxval=1.)
        clean = gcmd.get_float('CLEAN', None, minval=0.)
        exhaust = gcmd.get_float('EXHAUST', None, minval=0.)
        if speed is not None:
            self._save(SPEED_KEY, speed)
            self.inner_speed = speed
        if clean is not None:
            self._save(CLEAN_KEY, clean)
            self.clean_minutes = clean
            if self.phase == CLEANING:
                self.phase_end = self.phase_start + clean * 60.
        if exhaust is not None:
            self._save(EXHAUST_KEY, exhaust)
            self.exhaust_minutes = exhaust
            self.run_exhaust_minutes = exhaust  # also for a running clean
        gcmd.respond_info(
            'Air clean: inner fan at least %.0f%% for %.0f min, '
            'exhaust %.0f min' % (self.inner_speed * 100.,
                                  self.clean_minutes, self.exhaust_minutes))

    def cmd_stop(self, gcmd):
        if self.phase == IDLE:
            gcmd.respond_info('Air clean: not running')
        self._stop('by request')

    def cmd_status(self, gcmd):
        status = self.get_status(self.reactor.monotonic())
        gcmd.respond_info('Air clean: %s, %s, %.0f min left in this step' % (
            'ON' if self.enabled else 'OFF', status['phase'],
            status['minutes_left']))

    def get_status(self, eventtime):
        left = 0.
        if self.phase in (CLEANING, EXHAUSTING):
            left = max(0., self.phase_end - eventtime) / 60.
        return {'enabled': self.enabled, 'phase': self.phase,
                'minutes_left': round(left, 1)}


class SwitchStatus:
    """Shows the on/off setting as an output_pin, a toggle in Fluidd."""

    def __init__(self, air_clean):
        self.air_clean = air_clean

    def get_status(self, eventtime):
        return {'value': float(self.air_clean.enabled)}


def load_config(config):
    return OCAirClean(config)
