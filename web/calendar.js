// FullCalendar (MIT plugins only) and Floating UI, packed for the panel. app/static/calendar.js sets them up.
import "fullcalendar/skeleton.css";
import "fullcalendar/themes/monarch/theme.css";
import "fullcalendar/themes/monarch/palettes/green.css";
import { Calendar } from "fullcalendar";
import dayGrid from "fullcalendar/daygrid";
import interaction from "fullcalendar/interaction";
import multiMonth from "fullcalendar/multimonth";
import theme from "fullcalendar/themes/monarch";
import timeGrid from "fullcalendar/timegrid";

export const plugins = [theme, timeGrid, dayGrid, multiMonth, interaction];
export { Calendar };
export { computePosition, flip, offset, shift } from "@floating-ui/dom";
