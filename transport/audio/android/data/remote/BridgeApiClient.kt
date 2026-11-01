package com.example.data.remote

import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import okhttp3.Interceptor
import okhttp3.OkHttpClient
import retrofit2.Retrofit
import retrofit2.converter.moshi.MoshiConverterFactory
import java.util.concurrent.TimeUnit

/**
 * REST client for the voice bridge. Uses the bridge bearer token
 * (NOT the Google ID token: the bridge only accepts its own token).
 */
object BridgeApiClient {
    @Volatile
    private var cachedKey: String? = null

    @Volatile
    private var cachedApi: VoiceBridgeApiService? = null

    fun api(baseUrl: String, bearerToken: String): VoiceBridgeApiService? {
        val clean = baseUrl.trim().removeSuffix("/")
        if (clean.isBlank() || bearerToken.isBlank()) return null
        val key = "$clean|$bearerToken"
        cachedApi?.let { if (cachedKey == key) return it }
        val moshi = Moshi.Builder().addLast(KotlinJsonAdapterFactory()).build()
        val auth = Interceptor { chain ->
            chain.proceed(
                chain.request().newBuilder()
                    .addHeader("Authorization", "Bearer $bearerToken")
                    .build()
            )
        }
        val http = OkHttpClient.Builder()
            .addInterceptor(auth)
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .build()
        val api = Retrofit.Builder()
            .baseUrl("$clean/")
            .client(http)
            .addConverterFactory(MoshiConverterFactory.create(moshi))
            .build()
            .create(VoiceBridgeApiService::class.java)
        cachedKey = key
        cachedApi = api
        return api
    }

    fun invalidate() {
        cachedKey = null
        cachedApi = null
    }
}
