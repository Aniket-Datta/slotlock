FROM node:20-alpine

WORKDIR /app

# Install dependencies (lockfile used when present).
COPY package*.json ./
RUN npm install

COPY . .

EXPOSE 3000

CMD ["npm", "run", "dev"]
