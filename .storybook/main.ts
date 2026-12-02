import type { StorybookConfig } from '@storybook/react-vite';

const config: StorybookConfig = {
  stories: ['./*.stories.tsx'],
  addons: ['@storybook/addon-a11y', 'msw-storybook-addon'],
  framework: '@storybook/react-vite',
  staticDirs: ['./public'],
  core: { disableTelemetry: true },
  async viteFinal(config) {
    // Stories must never fall back to the installed app's API.
    return { ...config, server: { ...config.server, proxy: undefined } };
  },
};
export default config;
