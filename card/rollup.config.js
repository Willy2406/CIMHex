import resolve from "@rollup/plugin-node-resolve";
import commonjs from "@rollup/plugin-commonjs";
import terser from "@rollup/plugin-terser";

// Load .css imports as a string so the card can inject styles into its
// shadow root (global <head> CSS does not pierce shadow DOM).
const cssString = () => ({
  name: "css-string",
  transform(code, id) {
    if (id.endsWith(".css")) {
      return { code: `export default ${JSON.stringify(code)};`, map: null };
    }
    return null;
  },
});

export default {
  input: "src/weathermap-card.js",
  output: {
    file: "dist/weathermap-card.js",
    format: "module",
    sourcemap: true,
  },
  plugins: [cssString(), resolve(), commonjs(), terser()],
};