/** Series colours, checked for colour-blind separation on both card backgrounds.
 *  Given out in this order and never cycled: whatever does not fit goes in "Other". */
export const SERIES_COLORS = ['#7c5cff', '#0d9488', '#d97706', '#db2777', '#65a30d']
export const OTHER_COLOR = '#8b8b99'

/** The text, gridline and card colours a chart is drawn with. Kept in step with
 *  --muted, --border and --card in base.css: a canvas cannot read CSS variables. */
export function chartInk(dark: boolean): { text: string; grid: string; surface: string } {
  return dark
    ? { text: '#9696a4', grid: '#212129', surface: '#14141b' }
    : { text: '#62626f', grid: '#e6e6ee', surface: '#ffffff' }
}
