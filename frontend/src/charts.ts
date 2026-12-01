import { BarChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import { init, use } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";

use([BarChart, GridComponent, TooltipComponent, CanvasRenderer]);

export { init };

type ChartPalette = {
  ink: string;
  muted: string;
  line: string;
  surface: string;
  primary: string;
  secondary: string;
  warning: string;
};

export function watchChartPalette(draw: (palette: ChartPalette) => void) {
  function update() {
    const styles = getComputedStyle(document.documentElement);
    const color = (name: string) => styles.getPropertyValue(name).trim();
    draw({
      ink: color("--ink"),
      muted: color("--muted"),
      line: color("--border"),
      surface: color("--paper"),
      primary: color("--purple"),
      secondary: color("--purple-light"),
      warning: color("--error"),
    });
  }
  update();
  const observer = new MutationObserver(update);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  return () => observer.disconnect();
}
