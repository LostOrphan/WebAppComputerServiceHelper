import axios from "axios";

const api = axios.create({
    baseURL: import.meta.env.VITE_API_URL,
    withCredentials: true,
    headers:{
        'Content-Type': 'application/json',
        'Accept': 'application/json',
    },
});

let accessToken: string | null = null;
let refreshPromise: Promise<string> | null = null;

export const setAccessToken = (token: string | null) => {
    accessToken = token;
};

export const refreshAccessToken = (): Promise<string> => {
    if (!refreshPromise) {
        refreshPromise = axios.post<{ access: string }>(
            `${api.defaults.baseURL}/auth/token/refresh/`,
            {},
            { withCredentials: true },
        )
            .then(({ data }) => {
                setAccessToken(data.access);
                return data.access;
            })
            .finally(() => {
                refreshPromise = null;
            });
    }

    return refreshPromise;
};

api.interceptors.request.use(
    (config)=>{
        if(accessToken && config.headers){
            config.headers.Authorization = `Bearer ${accessToken}`;
        }
        return config;
    },
    (error) => Promise.reject(error)
);

api.interceptors.response.use(
    (response)=>response,
    async (error) => {
        const originalRequest = error.config;

        if(error.response?.status === 401 && !originalRequest._retry && !originalRequest.url?.includes('auth/token/')){
            originalRequest._retry = true;
            try {
                const access = await refreshAccessToken();
                originalRequest.headers.Authorization = `Bearer ${access}`;
                return api(originalRequest);
            } catch (refreshError) {
                setAccessToken(null);
                window.location.href='/work/login';
                return Promise.reject(refreshError);
            }
        }
        return Promise.reject(error);
    },
);
export default api;