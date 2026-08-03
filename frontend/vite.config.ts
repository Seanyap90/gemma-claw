import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { youtubeExtractPlugin } from "./vite.youtube-plugin";
import { cliKeyBridgePlugin } from "./vite.cli-key-plugin";

// https://vite.dev/config/
export default defineConfig(async () => ({
  plugins: [react(), tailwindcss(), youtubeExtractPlugin(), cliKeyBridgePlugin()],
}));
