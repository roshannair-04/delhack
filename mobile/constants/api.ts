import Constants from 'expo-constants';

// The phone has to reach the laptop running the API and socket server.
// In Expo Go the app is loaded from the laptop's dev server, so its address
// (hostUri, e.g. "192.168.1.15:8081") already is the laptop's LAN IP --
// no hardcoded IP to update when the Wi-Fi changes. To point somewhere else
// (tunnel mode, another machine), set EXPO_PUBLIC_BACKEND_IP in mobile/.env.
const devServerHost = Constants.expoConfig?.hostUri?.split(':')[0];

export const BACKEND_IP = process.env.EXPO_PUBLIC_BACKEND_IP || devServerHost || 'localhost';
export const FASTAPI_URL = `http://${BACKEND_IP}:8000`;
export const SOCKET_URL = `http://${BACKEND_IP}:4000`;
