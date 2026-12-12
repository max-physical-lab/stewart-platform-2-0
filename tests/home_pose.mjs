// The motion space's home pose (mm, deg): the built motion space's home.pose (space/home.py writes it), the one reader the JS
// tests share (the built number is not copied into the tests).
import { readFileSync } from 'node:fs';

export const HOME = JSON.parse(readFileSync(new URL('../web/assets/motion_space.json', import.meta.url), 'utf8')).home.pose;
