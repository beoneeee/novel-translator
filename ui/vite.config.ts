import { defineConfig } from "vite"
import tailwindcss from "@tailwindcss/vite"
import { fileURLToPath, URL } from "node:url"

export default defineConfig({
  plugins: [tailwindcss()],
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: {
    outDir: "../static",
    emptyOutDir: false,
    sourcemap: false,
    lib: {
      entry: fileURLToPath(new URL("./src/shell.tsx", import.meta.url)),
      name: "NovelTranslatorUI",
      formats: ["iife"],
      fileName: () => "ui-shell.js",
      cssFileName: "ui-shell",
    },
  },
})
